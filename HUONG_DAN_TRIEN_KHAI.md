# Hướng dẫn đưa "Dịch Addon Việt Hóa" lên web thật

## Vì sao không chạy trực tiếp trên hosting WordPress hiện tại?

WordPress chạy bằng PHP. Hosting WordPress thông thường (shared hosting,
cPanel...) **không cho chạy 1 tiến trình Python sống liên tục** như Flask.
Nên bắt buộc phải có **1 server riêng** chạy được Python, rồi mới nối trang
WordPress qua đó (bằng link hoặc nhúng iframe). WordPress vẫn là trang chính
của m, chỉ có mỗi công cụ dịch này nằm ở 1 địa chỉ khác thôi.

## Chọn nơi chạy server Python

Vài lựa chọn phổ biến, dễ tới khó/rẻ tới đắt:

| Nơi | Độ khó | Chi phí | Ghi chú |
|---|---|---|---|
| **Render.com / Railway.app** | Dễ nhất | Có gói miễn phí (giới hạn), trả phí ~5-7$/tháng nếu cần chạy 24/7 ổn định | Kéo thả code lên, tự động chạy, không cần biết Linux |
| **VPS riêng** (DigitalOcean, Vultr, Hetzner...) | Cần biết dùng SSH/Linux cơ bản | ~5$/tháng | Tự chủ nhất, m tự cài mọi thứ |
| **PythonAnywhere** | Dễ | Có gói miễn phí nhỏ | Giới hạn tài nguyên nhưng dễ set up |

Nếu m chưa rành server, khuyên dùng **Render.com** trước — không cần biết
lệnh Linux, kéo code lên là chạy.

## Cách 1: Deploy bằng Render.com (khuyên dùng nếu chưa rành server)

1. Đưa toàn bộ thư mục này (`app.py`, `tool_dich_fixed.py`, `templates/`,
   `requirements.txt`) lên 1 repo GitHub.
2. Vào [render.com](https://render.com) → **New** → **Web Service** → chọn
   repo vừa tạo.
3. Cấu hình:
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `gunicorn -w 1 --threads 4 --timeout 120 app:app`
     (LƯU Ý: PHẢI là `-w 1`, không phải `-w 2` - vì trạng thái job đang dịch
     được lưu trong RAM của tiến trình (`jobs = {}` trong app.py), nếu chạy
     2 tiến trình riêng biệt thì mỗi tiến trình có RAM riêng, dễ bị lỗi
     "không tìm thấy phiên dịch" khi request rơi vào tiến trình khác lúc
     nãy không xử lý job đó. Dùng `--threads 4` để vẫn xử lý được nhiều
     người dùng cùng lúc mà không bị lỗi này.)
   - **Instance type:** Free (thử trước) hoặc Starter nếu cần chạy ổn định
4. Bấm Deploy. Render sẽ cho m 1 địa chỉ dạng
   `https://ten-app-cua-m.onrender.com`.

## Cách 2: Deploy bằng VPS riêng (Ubuntu)

```bash
# Trên VPS, sau khi SSH vào:
sudo apt update && sudo apt install -y python3-pip python3-venv nginx

# Copy code lên VPS (vd qua scp hoặc git clone), rồi:
cd /duong/dan/toi/webapp
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Chạy thử bằng gunicorn (KHÔNG dùng "python app.py" cho server thật)
# LƯU Ý: -w 1 (không phải -w 2) - lý do xem ghi chú ở Cách 1 phía trên.
gunicorn -w 1 --threads 4 --timeout 120 --bind 127.0.0.1:8000 app:app
```

Sau đó cấu hình Nginx làm reverse proxy (để có domain/SSL đẹp), ví dụ file
`/etc/nginx/sites-available/dichaddon`:

```nginx
server {
    listen 80;
    server_name dich.tienesgaming.site;

    client_max_body_size 100M;   # phải >= MAX_UPLOAD_SIZE trong app.py

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_read_timeout 300s;   # dịch addon lớn có thể mất vài phút
    }
}
```

Rồi bật site + cài SSL miễn phí bằng Certbot:
```bash
sudo ln -s /etc/nginx/sites-available/dichaddon /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d dich.tienesgaming.site
```

Để app tự chạy lại khi VPS khởi động lại, tạo 1 service systemd
(`/etc/systemd/system/dichaddon.service`):
```ini
[Unit]
Description=Dich Addon Viet Hoa
After=network.target

[Service]
WorkingDirectory=/duong/dan/toi/webapp
ExecStart=/duong/dan/toi/webapp/venv/bin/gunicorn -w 1 --threads 4 --timeout 120 --bind 127.0.0.1:8000 app:app
Restart=always
User=www-data

[Install]
WantedBy=multi-user.target
```
```bash
sudo systemctl enable --now dichaddon
```

## Nối vào WordPress

Sau khi có địa chỉ chạy được (vd `https://dich.tienesgaming.site` hoặc link
Render), vào WordPress:

**Cách đơn giản nhất — nút bấm dẫn sang trang riêng:**
Thêm 1 nút/link trên trang WordPress trỏ thẳng tới địa chỉ đó, kiểu:
```html
<a href="https://dich.tienesgaming.site" class="button">Dịch Addon Ngay</a>
```

**Cách nhúng thẳng vào trang WordPress (iframe):**
Dùng block "Custom HTML" trong WordPress editor, dán:
```html
<iframe src="https://dich.tienesgaming.site"
        style="width:100%; height:900px; border:none; border-radius:10px;">
</iframe>
```
Lưu ý: 1 số theme/plugin bảo mật có thể chặn iframe từ domain khác — nếu bị
trắng trang, dùng cách nút bấm dẫn sang ở trên cho chắc.

## Cấu hình Link4m (vượt link 2 lần trước khi tải)

Trang đã tích hợp sẵn Link4m: sau khi dịch xong, người dùng phải bấm qua
**2 lượt vượt link Link4m** mới tải được file. Cần set 3 biến môi trường:

| Biến | Giá trị | Lấy ở đâu |
|---|---|---|
| `LINK4M_API_TOKEN` | API token của tài khoản Link4m | Đăng nhập **my.link4m.com** → mục **Quick Link** (trang này hiện sẵn "API token của bạn" ở đầu trang) → copy API token |
| `PUBLIC_BASE_URL` | Domain thật của web sau khi deploy, vd `https://dich-addon.onrender.com` | Chính là link Render/VPS cho m sau khi deploy xong |
| `SECRET_KEY` | 1 chuỗi ký tự ngẫu nhiên tự đặt, vd `x8k2m9p1q7w3` | Tự nghĩ ra, càng ngẫu nhiên càng tốt |

**Set biến môi trường trên Render.com:**
1. Vào trang Web Service vừa tạo → tab **Environment**
2. Bấm **Add Environment Variable**, thêm lần lượt 3 biến ở bảng trên
3. Bấm **Save Changes** — Render tự khởi động lại app với cấu hình mới

**Set biến môi trường trên VPS (nếu dùng systemd ở trên):**
Thêm vào file service, phần `[Service]`:
```ini
Environment="LINK4M_API_TOKEN=xxxxxxxxxxxx"
Environment="PUBLIC_BASE_URL=https://dich.tienesgaming.site"
Environment="SECRET_KEY=x8k2m9p1q7w3"
```
Rồi `sudo systemctl daemon-reload && sudo systemctl restart dichaddon`.

### Nếu mẫu link của Link4m khác với code đang có

Code hiện tại dùng đúng kiểu **"Quick Link"** của Link4m (xem mục
**my.link4m.com → Quick Link**) — không gọi API/JSON gì cả, chỉ tự ghép
chuỗi URL theo mẫu:
```
https://link4m.co/st?api=<TOKEN>&url=<URL_ĐÍCH_ĐÃ_ENCODE>
```
Link ghép ra chính là link để đưa cho người dùng bấm (Link4m tự hiện quảng
cáo rồi redirect). Nếu tài khoản của m thấy mẫu khác (vào **my.link4m.com
→ Quick Link** để xem đúng mẫu của m), chỉ cần sửa `LINK4M_QUICK_LINK_BASE`
và hàm `make_shortlink()` trong file **`link4m.py`** cho khớp — phần còn
lại của web không cần đổi gì.

### Nếu Link4m bị lỗi / hết hạn mức

App đã tự xử lý: nếu gọi API Link4m thất bại (sai token, hết quota, server
Link4m sập...), người dùng vẫn tải được file **trực tiếp** (không qua vượt
link) thay vì bị kẹt hoàn toàn — kèm 1 dòng ghi chú nhỏ trên trang cho m
biết để kiểm tra lại cấu hình. Log lỗi cụ thể sẽ hiện trong log server
(xem log qua dashboard Render, hoặc `journalctl -u dichaddon -f` trên VPS).


1. **Tốc độ dịch**: mỗi chuỗi text gọi 1 lần Google Translate (qua thư viện
   không chính thức `deep_translator`), addon càng nhiều chữ thì càng lâu
   (vài chục giây tới vài phút). Trang đã làm sẵn màn hình "đang dịch" để
   người dùng không bị đơ khi chờ.
2. **Rủi ro bị Google chặn tạm thời**: `deep_translator` dùng endpoint không
   chính thức của Google Dịch. Nếu nhiều người dùng cùng lúc, request dồn
   dập từ 1 IP server có thể bị Google tạm chặn (rate limit). Nếu gặp tình
   trạng này thường xuyên, cân nhắc:
   - Giãn cách bớt (tăng số giây `time.sleep` trong `tool_dich_fixed.py`), hoặc
   - Dùng **Google Cloud Translation API chính thức** (trả phí theo ký tự,
     nhưng ổn định, không lo bị chặn) — cần đổi phần gọi dịch sang dùng
     `google-cloud-translate` thay vì `deep_translator`.
3. **Dọn dẹp file cũ**: app đã tự động dọn các file/job cũ hơn 2 tiếng
   (chỉnh ở `JOB_MAX_AGE_SECONDS` trong `app.py`), tránh đầy ổ đĩa server
   theo thời gian.
4. **Giới hạn dung lượng upload**: mặc định 80MB/file (`MAX_UPLOAD_SIZE`
   trong `app.py`). Nhớ đổi `client_max_body_size` trong Nginx cho khớp nếu
   dùng VPS.
5. **Đổi `SECRET_KEY`**: trong `app.py` có dòng
   `app.secret_key = os.environ.get("SECRET_KEY", "...")` — khi triển khai
   thật, đặt biến môi trường `SECRET_KEY` thành 1 chuỗi ngẫu nhiên riêng của
   m, đừng để giá trị mặc định trong code.
