# 08 · Ngữ cảnh & token

> **Phiên bản:** `1.185.14-beta`

Tiết kiệm token là một **nguyên tắc kiến trúc**, không phải tối ưu phụ. Tài liệu này mô tả
cách nạp và bàn giao ngữ cảnh.

`prose_budget.py --json` giữ nguyên payload `commandLoad`, `taskLoad`, core sizes và ngân sách
cũ; mặc định không dựng graph. Chỉ `--potential discuss` mới thêm `potentialInstructionLoad`
cho command đã chọn; `--potential all` (hoặc `--potential` không selector) yêu cầu mọi command
tường minh. Graph tham chiếu skill/prose bắc cầu, chống vòng lặp, đếm mỗi file một lần theo
command. `potentialBytes` là byte có thể nạp, không phải token runtime; graph ghi
unresolved và cạnh conditional theo heuristic, không biết mọi đường discovery động.

Đo thực tế bằng `model_bench.py` giữ input/output/cached/reasoning tokens tách khỏi ước lượng
byte/token. Missing telemetry là null. Input/output là tổng inclusive; cached/reasoning là
tập con, không cộng lần hai vào token/cost. Giá phải có nguồn/ngày/đơn vị được cung cấp hoặc
kiểm chứng; không coi ít CLI call là tổng chi phí thấp hơn. Report có coverage, số mẫu và độ
biến thiên; so tốc độ phải xem quality/regression và evidence cùng lúc. Xem
[collection/schema](../../plugins/axon/tests/bench/model/README.md).

---

## 1. Chỉ đọc theo nhu cầu

Một lệnh chỉ được nạp **đúng phần cần** cho bước hiện tại:

1. `state.json` — index dự án (nhỏ).
2. Hồ sơ của **task được chọn** (không phải mọi task).
3. Artifact cần cho **bước hiện tại** (ví dụ `/axon:execute` đọc `plan.md`, không đọc toàn bộ
   nghiên cứu).
4. `summary.md` của bước trước để nối ngữ cảnh.

**Không** tự động nạp toàn bộ spec, plan, nghiên cứu và log của mọi task.

## 2. Artifact phân lớp

| Tệp | Vai trò | Kích thước/đặc tính |
| :-- | :-- | :-- |
| `state.json` | Metadata định tuyến | Nhỏ, đọc ở hầu hết lệnh |
| `task.md` | Mục tiêu & phạm vi | Ngắn |
| `spec.md` | Thiết kế đã duyệt | Đọc khi lập kế hoạch/thực thi |
| `plan.md` | Kế hoạch thực thi | Đọc khi thực thi |
| `summary.md` | Bàn giao ngữ cảnh | Ngắn — đọc **đầu tiên** khi khôi phục |
| `progress.json` | Tiến độ máy-đọc | Nhỏ |
| `events.jsonl` | Nhật ký máy chỉ-thêm | Chỉ đọc khi audit/debug |
| `journal.md` | Nhật ký người-đọc (quyết định) | Khi khôi phục, đọc **tail** N mục gần nhất |

## 3. Bàn giao ngữ cảnh qua `summary.md`

Sau mỗi bước, cập nhật `summary.md` ngắn gọn để bước/agent sau nối tiếp mà không phải đọc lại
toàn bộ:

```text
Goal              mục tiêu task
Approved decisions các quyết định đã chốt
Completed         đã làm xong gì
Remaining         còn lại gì
Risks             rủi ro/điểm cần chú ý
Next command      lệnh nên chạy tiếp
Required files    tệp cần mở cho bước tiếp
```

Agent mới **đọc `summary.md` trước**, chỉ mở artifact đầy đủ khi thực sự cần.

## 4. Không lặp nội dung

Không sao chép toàn bộ spec vào plan, vào prompt của implementer, và vào gói rà soát. Dùng
**đường dẫn tệp + trích đoạn liên quan**. Artifact lớn được truyền **qua tệp**, không dán
nguyên văn vào prompt — bảo vệ cửa sổ ngữ cảnh của bộ điều phối.

## 5. Khôi phục sau nén ngữ cảnh

Sau khi context bị nén hoặc đổi phiên: khôi phục từ `state.json` + `summary.md` (+
`progress.json` nếu đang chạy song song). **Không** dựa vào trí nhớ hội thoại. Các commit mà
`progress.json` tham chiếu vẫn nằm trong git; tin trạng thái + git log hơn là ký ức.

Nếu không có `activeTaskId` hoặc người dùng không nhớ task, không nạp hàng loạt artifact.
Chạy `/axon:tasks`: chỉ đọc index + lease metadata để hiện task open; chỉ sau khi người dùng chọn
mới đọc `summary.md`/`progress.json` của đúng task đó.

## 6. Preset budget khi chạy

Có thể gắn nhãn budget cho một run:

```text
/axon:execute TASK-001 --budget economy | balanced | quality
```

Command truyền budget cho helper và lưu trong run bounded, không có trường `budget` trong task record.
Inline giữ mode caller đã chọn, kiểm tra tuần tự bởi coordinator; subagent dùng reviewer theo từng bước.

| Preset | Kiểm tra từng mục |
| --- | --- |
| `economy` | Việc cơ học 1–2 file, spec đủ, không tín hiệu rủi ro: gộp spec và chất lượng code, sửa Critical |
| `balanced` | Spec pass rồi kiểm chất lượng code; sửa Critical và Important |
| `quality` | Đủ balanced, soi thêm giả định/edge case; reviewer mạnh nhất nếu runtime cho chọn |

Concurrency, security/auth, integration nhiều file hoặc chưa chắc phân loại luôn giữ balanced trở lên.
Spec chưa đạt phải sửa; findings hoãn vẫn ghi progress và chuyển cho review cuối. Mọi preset giữ verify
và review độc lập toàn task; inline do caller/orchestration sở hữu, thiếu reviewer thì báo blocker.
Helper trả về ở review, không tự chạy finishing/ship. Engine enforce bounds, evidence và lifecycle gates;
nghi thức trên là chỉ dẫn cho agent, không bảo đảm chất lượng hay tiết kiệm token tự động.

## 7. Liên hệ phân bổ model

Tối ưu token đi cùng việc chọn hạng model theo độ phức tạp (việc cơ học → model rẻ; phán đoán
thiết kế / rà soát toàn nhánh → model mạnh). Chỉ chọn model bằng capability runtime gọi được;
inline kế thừa model phiên, thiếu override phải ghi giới hạn. Coordinator model do host quản lý;
không tự suy diễn lệnh đổi model. Các tier chung chưa chứng minh chất lượng ngang nhau giữa model/host.
Thiếu context thì bổ sung; lỗi reasoning thì tăng capability nếu có hoặc báo caller; lỗi lặp cần đổi
cách làm hay báo blocker, không retry nguyên trạng.
