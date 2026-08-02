"""
Tích hợp Link4m.co (rút gọn link kiếm tiền) — dùng để bắt người tải file
phải "vượt link" trước khi lấy được file đã dịch.

QUAN TRỌNG - ĐÃ SỬA LẠI ĐÚNG THEO ẢNH CHỤP TRANG "Quick Link" CỦA Link4M:

Link4M KHÔNG dùng kiểu API "gọi lên trả về JSON chứa shortenedUrl" như bản
trước (đó là bug - domain sai (.com thay vì .co) + endpoint sai (/api thay
vì /st) + không có API dạng đó thật).

Link4M thật ra dùng kiểu "Quick Link": bạn TỰ GHÉP CHUỖI URL theo đúng mẫu
    https://link4m.co/st?api=<API_TOKEN>&url=<LINK_ĐÍCH_ĐÃ_ENCODE>
và đưa thẳng URL đó cho người dùng bấm — không cần gọi HTTP request nào lên
Link4M trước cả. Khi người dùng bấm vào, chính Link4M sẽ hiện trang quảng
cáo trung gian rồi tự redirect sang link đích. Vì vậy hàm bên dưới không
gọi `requests` nữa, chỉ ghép chuỗi.

Nếu sau này Link4M đổi mẫu URL, chỉ cần sửa lại LINK4M_QUICK_LINK_BASE và
hàm `make_shortlink()` bên dưới cho khớp - phần còn lại của app không cần
đổi gì (app.py chỉ gọi `make_double_shortlink()`).
"""

import os
from urllib.parse import quote

LINK4M_API_TOKEN = os.environ.get("LINK4M_API_TOKEN", "")
LINK4M_QUICK_LINK_BASE = "https://link4m.co/st"


class ShortenError(Exception):
    pass


def make_shortlink(target_url: str) -> str:
    """Ghép target_url thành 1 "Quick Link" của Link4m. Đây KHÔNG phải là 1
    lệnh gọi mạng - chỉ là ghép chuỗi URL theo đúng mẫu Link4m yêu cầu, nên
    không bao giờ bị lỗi timeout/JSON như kiểu API cũ."""
    if not LINK4M_API_TOKEN:
        raise ShortenError("Chưa cấu hình LINK4M_API_TOKEN (biến môi trường).")
    encoded_target = quote(target_url, safe="")
    return f"{LINK4M_QUICK_LINK_BASE}?api={LINK4M_API_TOKEN}&url={encoded_target}"


def make_double_shortlink(final_url: str) -> str:
    """Bọc final_url qua Link4m 2 LẦN liên tiếp, để người tải phải vượt link
    2 lượt mới tới được file thật:
        final_url  --(vượt link lần 2)-->  link_vong_1  --(vượt link lần 1)-->  link_ngoai_cung
    Trả về link ngoài cùng để đưa cho người dùng bấm vào."""
    link_vong_1 = make_shortlink(final_url)
    link_ngoai_cung = make_shortlink(link_vong_1)
    return link_ngoai_cung
