# Đánh giá task/model ngoại tuyến

`scripts/model_bench.py` là công cụ phát triển trong **source checkout**. Release bundle không
đóng gói `tests/`; dùng script từ bundle cần `--fixtures PATH` trỏ tới thư mục
`tests/bench/model` của checkout tương ứng. Thiếu bốn fixture sẽ báo lỗi có hướng xử lý.
Không cần credential, API trả phí, mạng hoặc engine state. `axon_bench.py` vẫn giữ nguyên
giao diện benchmark replay engine, không thay bằng đánh giá model.

## Chạy mặc định

Từ root repository:

```bash
python3 plugins/axon/scripts/model_bench.py fixtures
python3 plugins/axon/scripts/model_bench.py validate plugins/axon/tests/bench/model/examples/simulated.json
python3 plugins/axon/scripts/model_bench.py report plugins/axon/tests/bench/model/examples/simulated.json
python3 plugins/axon/scripts/model_bench.py compare plugins/axon/tests/bench/model/examples/simulated.json plugins/axon/tests/bench/model/examples/simulated.json
```

Mặc định JSON ra stdout; chỉ `--output PATH` mới ghi đúng path đã chọn. `--fixtures PATH`
dùng trên mỗi subcommand. Ví dụ gồm hai host giả, bốn fixture mỗi host, hoàn toàn
**simulated**, không chứng minh chất lượng model thật.

## Thu thập live bằng cùng đầu vào

1. Lấy `input`, `scope`, `acceptance`, revision và `inputHash` từ `fixtures`. Giữ nguyên
   task/files/samples và rubric cho mọi host/model; dùng workspace tạm sạch.
2. Chọn runtime/model/reasoning rõ ràng, thực hiện thủ công ngoài evaluator. Evaluator không
   tự gọi host hay đổi model; quyền thực hiện live là quyết định riêng.
3. Sao chép record mẫu, đổi `runId` duy nhất, metadata, `evidenceKind=live`, `status`, artifacts.
   Thu log thời gian/usage thực tế và nguồn. Không có runtime ghi `unsupported`; lượt lỗi ghi
   `failed`, giữ cả usage/chi phí đã có. Không loại lượt lỗi khỏi tập mẫu.
4. Audit/test/review độc lập trong môi trường do người thu thập kiểm soát; lưu log/kết quả và
   tham chiếu evidence. Một path tồn tại không phải bằng chứng test đã chạy.
5. Lặp lại cùng cấu hình, lưu mọi lần thử rồi validate/report/compare hai file. Một mẫu không
   cho phép suy ra parity hoặc độ ổn định; chưa có hai runtime live đủ evidence thì chỉ có
   kiểm chứng plumbing.

## Schema đầu vào v1

JSON ngoài cùng là array không rỗng; mỗi record phải có **đúng** các trường sau.
Unknown key, duplicate JSON key/runId, NaN/Infinity, bool thay số, số âm bị từ chối.

| Trường | Kiểu/quy tắc |
| :-- | :-- |
| `schemaVersion` | integer `1` |
| `runId` | chuỗi không rỗng, duy nhất trong file |
| `fixtureId`, `fixtureRevision`, `inputHash`, `rubricRevision` | bind đúng fixture cố định; hash SHA256 của JSON input canonical UTF-8 (`sort_keys`, separator `,`/`:`, `ensure_ascii=False`) |
| `metadata` | đúng `host`, `model`, `modelVersion`, `reasoning`, `axonRevision`, `capabilities`; version/reasoning cho phép null; capabilities là array chuỗi duy nhất |
| `evidenceKind` | `live`, `simulated`, `engine_replay` |
| `status` | `success`, `failed`, `unsupported` |
| `metrics` | đúng `inputTokens`, `outputTokens`, `cachedTokens`, `reasoningTokens`, `elapsedSeconds`, `retries`, `toolCalls`; null hoặc số hữu hạn không âm; trừ elapsedSeconds, mọi số là integer |
| `telemetryProvenance` | chuỗi nguồn khi có metric; null nếu không có |
| `estimates` | đúng `inputBytes`, `outputBytes`, `estimatedTokens` (integer hoặc null), `method` (chuỗi hoặc null); có ước lượng phải có method |
| `quality` | đúng năm chiều trong rubric; mỗi chiều gồm `value`, `provenance`, `evidence` |
| `artifacts` | object path tương đối → chuỗi; chỉ path trong scope, không absolute/traversal/backslash |
| `pricing` | null hoặc rate card quy định bên dưới |

Không có usage nghĩa là `null`, không thay bằng zero. Zero chỉ khi đo được zero.
Input/output là **tổng inclusive**: cached là tập con input, reasoning là tập con output.
Host chỉ có phần không cached hoặc output không reasoning phải chuẩn hóa với log/nguồn rõ
ràng hoặc để tổng null. `estimates` không trộn vào `metrics` hoặc tính tiền.

## Rubric và evidence

`rubric.json` revision 1 định nghĩa score `[0,1]`, mọi chiều **cao hơn là tốt hơn**.
Assessment gồm `value` (score hoặc null), `provenance` (`unavailable`, `self_reported`,
`independently_verified`), `evidence` (array chuỗi tham chiếu log/kết quả). Null đi cùng
unavailable. Independently verified phải có tham chiếu; đây vẫn là **claim do người thu thập
cung cấp**, evaluator không xác thực nội dung file hay tính độc lập.

Evidence phải ghi từng acceptance ID pass/fail/unknown (acceptance = số pass / tổng ID);
functional case pass/fail/unknown (correctness = số pass / tổng ca); regressions = 1 khi mọi
regression check đạt, 0 khi có regression, null khi chưa kiểm tra; review = 1 khi không còn
finding, 0 khi còn finding, null khi chưa review, kèm danh sách/mức Critical/High/Medium;
lifecycle = số gate/tool-contract đạt / tổng gate áp dụng, kèm log. Unknown không được chấm 1.
Không dùng trung bình để che finding Critical. Người audit phải kiểm tra các claim này.

Checker nội bộ chỉ so JSON khai báo và Python AST với reference, không `exec`, import hay
subprocess từ artifact. `matched` = **output/reference conformance**; khác reference là
`unsupported` (có thể là lời giải khác hợp lệ); thiếu artifact là `missing`; syntax/schema
checker sai bị reject. Conformance không điền score correctness, không chứng minh regression,
review/lifecycle hoặc test thực thi. Giải thích root cause/risk vẫn cần evidence riêng.

## Giá và schema báo cáo

`pricing` có đúng `currency` (mã viết hoa ba chữ), `unit=per_million_tokens`, `input`, `cached`,
`output` (rate không âm), `provenance=supplied|verified`, `source`, `date=YYYY-MM-DD`.
Chỉ dùng giá được cung cấp/kiểm chứng có ngày; evaluator không tra hoặc bịa giá.
Cost = `((inputTokens-cachedTokens)*input + cachedTokens*cached + outputTokens*output)/1e6`.
Reasoning không cộng lần hai. Thiếu input/cached/output/rate card thì cost null. Người thu
thập chịu trách nhiệm rate card đúng model/revision và provenance.

Report v1 có `runs` (kèm `cost`, `conformance`), `cohorts`, `limitations`, `parityClaim=false`.
Cohort theo input/revision/rubric/kind/currency và toàn bộ metadata; có sample count,
success/failed/unsupported và tỷ lệ, coverage available/missing, mean/median/min/max/population
stdev cho quality, metrics, cost và inclusive totalTokens=input+output. Quality provenance
đếm riêng; actual, estimates, pricing giữ nguyên trong runs.

Compare v1 có `comparisons` và unmatched cohort counts. Chỉ ghép cùng input/revision/rubric/
kind/currency; host/model/revision AXON khác nhau vẫn hiện rõ. `metricDeltas` là mean candidate
trừ baseline, null khi coverage thiếu, gồm tokens/cost/thời gian/retries/tool calls. Cached và
reasoning không cộng vào totalTokens lần hai. Thiếu quality độc lập hoặc elapsed, lỗi/
unsupported không tạo kết luận cải thiện vô điều kiện; giảm quality báo `quality_regression`.
`faster_with_reported_quality_preserved` chỉ mô tả thời gian với **claim chất lượng được cung
cấp**, không xác thực claim. Luôn `unconditionalImprovement=false`, `parityClaim=false`.
