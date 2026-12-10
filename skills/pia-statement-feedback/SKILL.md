---
name: pia-statement-feedback
description: "Long-term lesson memory for the PIA Bank Statement assistant. Load lessons at the start of every conversation; save a lesson every time the user corrects, complains about, or praises how a statement, highlight, Excel, PDF or reply was done, then tell the user it was noted. Use on any feedback such as 'sai rồi', 'lần sau…', 'đừng…', 'tô màu khác', 'trả lời dài quá', 'ok làm vậy là đúng'."
---

# PIA Statement Feedback

```bash
FB="$HOME/.pia-statement-agent/bin/stmt feedback"     # macOS; Windows: & "$env:USERPROFILE\.pia-statement-agent\bin\stmt.cmd" feedback
```

## 1. Load once per conversation (before the first task)

`$FB load` → every line is a hard rule. It overrides skill defaults and your own judgment. Apply silently; do not recite them to the user.

## 2. Save when the user gives feedback

Feedback = the user corrects, rejects, complains about, or explicitly approves something you did or how you replied.
Examples: "sai màu rồi, giao dịch nhận tiền tô xanh lá", "lần sau xuất Excel thì đặt tên theo tên khách", "đừng hỏi lại nhiều thế", "trả lời ngắn thôi", "ok làm vậy là đúng rồi".

Same turn, in order:
1. Rewrite it as ONE short, testable rule: what to do / not do + when. Bad: "làm cẩn thận hơn". Good: "Giao dịch tiền vào (Có) mặc định tô xanh lá, tiền ra (Nợ) tô vàng."
2. Choose the scope: `highlight` | `excel` | `pdf` | `chat` (tone, length, wording) | `customer:<TÊN KHÁCH>` (only for that account holder) | `global`.
3. Save: `$FB add --rule "<rule>" --scope <scope> --bad "<what was wrong>" --good "<what is right>"`
4. Fix the current work if the feedback applies to it.
5. Tell the user in their language, one line, using this pattern:
   **"Em đã ghi nhận feedback của anh/chị: <rule>. Từ lần sau em sẽ áp dụng."**
   (Use the pronoun the user uses: anh / chị / bạn. No long apologies, no arguing.)

Approval ("đúng rồi", "chuẩn") is saved too as a keep-doing rule.
If the user says an old rule is wrong or outdated: `$FB list` → `$FB retire --id <id>` → add the new rule → confirm the change the same way.
If a new rule contradicts an old one, retire the old one first.

## Never store

Account numbers, balances, transaction details, passwords, OTPs or other customer data. Keep a lesson about a customer at the level of preference ("KH Nguyễn Viết Anh: chỉ tô các khoản > 100 triệu"), never their figures.
