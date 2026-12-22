from __future__ import annotations

from collections.abc import Mapping
import json
import pathlib
import re
import tempfile


AXON_PROMPT_MARKER = "<!-- axon:vscode-chat-prompt:generated -->"
COMMAND_NAME_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")


def resolve_prompt_directory(
    platform: str, home: pathlib.Path, environ: Mapping[str, str]
) -> pathlib.Path:
    if platform == "darwin":
        return home / "Library" / "Application Support" / "Code" / "User" / "prompts"
    if platform.startswith("linux"):
        configured_home = environ.get("XDG_CONFIG_HOME")
        if configured_home:
            config_home = pathlib.Path(configured_home)
            if not config_home.is_absolute():
                raise RuntimeError("XDG_CONFIG_HOME must be an absolute path")
        else:
            config_home = home / ".config"
        return config_home / "Code" / "User" / "prompts"
    if platform == "win32":
        appdata = environ.get("APPDATA")
        if not appdata:
            raise RuntimeError("APPDATA is required to locate the VS Code user profile")
        return pathlib.Path(appdata) / "Code" / "User" / "prompts"
    raise RuntimeError(f"unsupported platform for VS Code Chat prompts: {platform}")


def _reference(path: pathlib.Path, home: pathlib.Path) -> str:
    resolved = path.resolve()
    try:
        relative = resolved.relative_to(home.resolve())
    except ValueError:
        return resolved.as_posix()
    return f"~/{relative.as_posix()}"


def render_prompt(runtime: pathlib.Path, home: pathlib.Path) -> str:
    skill = _reference(runtime / "skills" / "using-axon" / "SKILL.md", home)
    command = _reference(runtime / "commands" / "axon.md", home)
    return (
        "---\n"
        "name: axon\n"
        "description: AXON front door for project context, task routing, and workflow help\n"
        "argument-hint: [request or question]\n"
        "agent: agent\n"
        "---\n"
        f"{AXON_PROMPT_MARKER}\n\n"
        "Use AXON as the front door for the request after `/axon`. First read and follow "
        f"#file:{skill} and #file:{command}. Treat this as GitHub Copilot Chat in VS Code, "
        "not the Copilot CLI. If either installed file cannot be read, explain that the AXON "
        "runtime is unavailable instead of pretending the workflow ran.\n"
    )


def _frontmatter_value(value: str) -> str:
    value = value.strip()
    if value.startswith('"') and value.endswith('"'):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid quoted command metadata: {value}") from exc
        if not isinstance(parsed, str):
            raise ValueError(f"command metadata must be a string: {value}")
        return parsed
    if value.startswith("'") and value.endswith("'"):
        return value[1:-1].replace("''", "'")
    return value


def _command_metadata(command_file: pathlib.Path) -> tuple[str, str, str]:
    try:
        lines = command_file.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise ValueError(f"command is not valid UTF-8: {command_file}") from exc
    if not lines or lines[0] != "---":
        raise ValueError(f"command is missing YAML frontmatter: {command_file}")
    try:
        end = lines.index("---", 1)
    except ValueError as exc:
        raise ValueError(
            f"command has unterminated YAML frontmatter: {command_file}"
        ) from exc

    fields: dict[str, str] = {}
    for line in lines[1:end]:
        key, separator, value = line.partition(":")
        if separator and key in {"name", "description", "argument-hint"}:
            fields[key] = _frontmatter_value(value)

    command_name = fields.get("name", command_file.stem)
    if not COMMAND_NAME_PATTERN.fullmatch(command_name):
        raise ValueError(f"command has an unsupported name: {command_name}")
    description = fields.get("description")
    if not description:
        raise ValueError(f"command is missing a description: {command_file}")
    return command_name, description, fields.get("argument-hint", "")


def render_command_prompts(
    command_source: pathlib.Path, runtime: pathlib.Path, home: pathlib.Path
) -> dict[str, str]:
    skill = _reference(runtime / "skills" / "using-axon" / "SKILL.md", home)
    commands_dir = command_source / "commands"
    command_files = sorted(commands_dir.glob("*.md"))
    if not command_files:
        raise FileNotFoundError(f"no AXON commands found in {commands_dir}")

    prompts: dict[str, str] = {}
    for command_file in command_files:
        command_name, description, argument_hint = _command_metadata(command_file)
        prompt_name = "axon" if command_name == "axon" else f"axon-{command_name}"
        filename = f"{prompt_name}.prompt.md"
        if filename in prompts:
            raise ValueError(f"multiple AXON commands map to /{prompt_name}")

        if command_name == "axon":
            prompts[filename] = render_prompt(runtime, home)
            continue

        command = _reference(runtime / "commands" / command_file.name, home)
        metadata = [
            "---",
            f"name: {prompt_name}",
            f"description: {json.dumps(f'AXON — {description}', ensure_ascii=False)}",
        ]
        if argument_hint:
            metadata.append(f"argument-hint: {json.dumps(argument_hint, ensure_ascii=False)}")
        metadata.extend(
            [
                "agent: agent",
                "---",
                f"{AXON_PROMPT_MARKER}",
                "",
                f"Use AXON command `/{prompt_name}` for this request. Read and follow "
                f"#file:{skill} and #file:{command}. Treat any text supplied with the "
                "slash prompt as this command's arguments. If either installed file cannot "
                "be read, explain that the AXON runtime is unavailable instead of pretending "
                "the workflow ran.",
                "",
            ]
        )
        prompts[filename] = "\n".join(metadata)

    return prompts


def _validate_prompt_destination(destination: pathlib.Path) -> None:
    if destination.is_symlink():
        raise FileExistsError(f"refusing to replace symlink prompt: {destination}")
    if not destination.exists():
        return
    current_bytes = destination.read_bytes()
    if AXON_PROMPT_MARKER.encode("utf-8") not in current_bytes:
        raise FileExistsError(f"refusing to overwrite unowned prompt: {destination}")
    try:
        current_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FileExistsError(
            f"refusing to update prompt with invalid UTF-8 content: {destination}"
        ) from exc


def write_prompt_file(
    destination: pathlib.Path, content: str, *, dry_run: bool = False
) -> bool:
    _validate_prompt_destination(destination)
    if destination.exists():
        current_bytes = destination.read_bytes()
        current = current_bytes.decode("utf-8")
        if current == content:
            return False
    if dry_run:
        return False

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = pathlib.Path(temporary.name)
            temporary.write(content)
        temporary_path.replace(destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return True


def write_prompt_files(
    prompt_directory: pathlib.Path,
    prompts: Mapping[str, str],
    *,
    dry_run: bool = False,
) -> list[pathlib.Path]:
    destinations: list[tuple[pathlib.Path, str]] = []
    for filename, content in sorted(prompts.items()):
        if (
            pathlib.PurePath(filename).name != filename
            or not filename.endswith(".prompt.md")
        ):
            raise ValueError(f"invalid VS Code prompt filename: {filename}")
        destination = prompt_directory / filename
        _validate_prompt_destination(destination)
        destinations.append((destination, content))

    changed: list[pathlib.Path] = []
    for destination, content in destinations:
        if write_prompt_file(destination, content, dry_run=dry_run):
            changed.append(destination)
    changed.extend(prune_stale_prompts(prompt_directory, prompts, dry_run=dry_run))
    return changed


def prune_stale_prompts(
    prompt_directory: pathlib.Path,
    prompts: Mapping[str, str],
    *,
    dry_run: bool = False,
) -> list[pathlib.Path]:
    """Remove AXON-generated prompts whose command no longer ships.

    Only regular files named like an AXON prompt and carrying the generated
    marker are removed; user-owned prompts and symlinks are never touched.
    """
    if not prompt_directory.is_dir():
        return []
    removed: list[pathlib.Path] = []
    for path in sorted(prompt_directory.glob("axon*.prompt.md")):
        name = path.name
        if name in prompts or not (name == "axon.prompt.md" or name.startswith("axon-")):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        if AXON_PROMPT_MARKER.encode("utf-8") not in path.read_bytes():
            continue
        if not dry_run:
            path.unlink()
        removed.append(path)
    return removed
