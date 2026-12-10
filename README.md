# PIA Bank Statement

Agent cho nhân viên xử lý sổ phụ Techcombank (T24). Agent làm được các việc sau:
- Đọc file PDF sao kê.
- Highlight giao dịch theo yêu cầu bằng lời.
- Xuất file Excel giống mẫu sổ phụ để xem và sửa.
- Xuất PDF gửi khách. File này là **chính file gốc của ngân hàng**, trùng từng điểm ảnh, chỉ thêm highlight.

## Cấu trúc

```
assistant/rules.md                 System prompt của Agent (tiếng Anh; Agent trả lời bằng tiếng Việt)
install.sh                         Bộ cài 1 dòng (tải công cụ, cài Python riêng, đăng ký skill vào PIA Cowork)
skills/pia-bank-statement/         Skill chính và CLI `stmt`: extract · find · mark · excel · sync · pdf · verify
skills/pia-statement-feedback/     Skill ghi nhớ feedback (lưu tại ~/.pia-statement-agent/feedback.jsonl)
demo/                              Hai file mẫu và kết quả xuất (work_*/out/)
```

## Cài trên máy khác

Agent chuyển sang máy khác **không mang theo công cụ**. Lần đầu dùng, Agent tự chạy lệnh cài (khoảng 1–2 phút, không cần quyền admin):

```bash
# macOS
curl -fsSL https://raw.githubusercontent.com/alextran8320/pia-bank-statement/main/install.sh | bash
# Windows (PowerShell)
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/alextran8320/pia-bank-statement/main/install.ps1 | iex"
```

Cài xong sẽ có lệnh `~/.pia-statement-agent/bin/stmt` (Windows: `stmt.cmd`), và 2 skill được tự đăng ký vào PIA Cowork của máy đó. Muốn cập nhật thì chạy lại đúng lệnh trên.

## Quy trình

1. Nhân viên gửi file PDF sao kê. Agent đọc file, đối chiếu số dư từng dòng với tổng Nợ, tổng Có và số dư cuối kỳ của ngân hàng, rồi báo tóm tắt.
2. Nhân viên yêu cầu bằng lời, ví dụ: "tô vàng các khoản nhận từ Vietcombank trên 100 triệu", "rút ATM tô cam".
3. Nhân viên yêu cầu "xuất Excel". Trong file:
   - Cột **Đánh dấu** chọn màu và dòng đổi màu ngay.
   - Cột **Ghi chú** dùng để ghi chú nội bộ.
   - Tự tô màu bằng tay cũng được.
   - Bản in của Excel giống mẫu sổ phụ.
4. Nhân viên gửi lại file Excel đã sửa. Agent đồng bộ (sync) thay đổi về.
5. Nhân viên yêu cầu "xuất PDF". Agent tạo file PDF gửi khách, rồi tự so từng điểm ảnh với bản gốc (**VERIFY PASS** mới giao file).

## Những điểm đã kiểm chứng

| | `2026.pdf` (PDF có text, 39 trang) | `13.pdf` (Print to PDF, chữ đã thành hình vẽ, 18 trang) |
|---|---|---|
| Giao dịch đọc được | 361 | 176 (OCR tiếng Việt của macOS) |
| Khớp chuỗi số dư, tổng Nợ/Có, số dư cuối kỳ | Khớp 100% | Khớp 100% (6 dòng tự sửa từ chuỗi số dư) |
| PDF xuất ra so với bản gốc | Giống từng pixel ngoài vùng highlight | Giống từng pixel ngoài vùng highlight |
| Thời gian đọc | ~1 giây | ~1 phút (OCR song song, có cache, chạy lại được nếu bị ngắt) |

## Nguyên tắc cứng

- PDF gửi khách không bao giờ bị sửa nội dung ngân hàng in ra. Phần sửa số liệu trong Excel chỉ phục vụ phân tích.
- Agent từ chối yêu cầu sửa số tiền, tên, ngày hoặc số dư trên PDF, vì như vậy là làm giả chứng từ ngân hàng.
- Mọi feedback của người dùng được lưu thành quy tắc. Agent xác nhận: *"Em đã ghi nhận feedback của anh/chị: …"*.

## Yêu cầu

- macOS hoặc Windows. File in/scan cần OCR: macOS dùng Apple Vision; Windows dùng OCR có sẵn (nên cài thêm gói OCR tiếng Việt, nếu không có thì dùng tiếng Anh, vẫn đọc được bảng T24).
- Lần chạy đầu, `stmt` tự tạo môi trường Python tại `~/.pia-statement-agent/venv`, mất khoảng 1 phút.
