"""
Web Dịch Addon - Tienes Gaming
================================
Backend Flask cho công cụ dịch addon Minecraft Bedrock sang tiếng Việt.
Chạy nền (không đồng bộ) để không bị timeout khi addon lớn/nhiều string.

CHẠY THỬ Ở MÁY (development):
    pip install -r requirements.txt --break-system-packages
    python app.py
    -> mở http://127.0.0.1:5000

CHẠY THẬT (production) - xem HUONG_DAN_TRIEN_KHAI.md để biết chi tiết,
tóm tắt: dùng gunicorn phía sau Nginx, KHÔNG dùng lệnh "python app.py"
để chạy thật (server dev của Flask không chịu được nhiều người dùng cùng lúc).
"""

import os
import time
import uuid
import shutil
import threading
import traceback
from pathlib import Path

from flask import (
    Flask, request, render_template, redirect, url_for,
    send_file, jsonify, flash, abort
)

import tool_dich_fixed as dich
import link4m

BASE_DIR = Path(__file__).resolve().parent
WORK_DIR = BASE_DIR / "work"
WORK_DIR.mkdir(exist_ok=True)

# Domain PUBLIC của trang web sau khi đã deploy thật (vd
# "https://dich-addon.onrender.com" hoặc "https://dich.tienesgaming.site").
# Link4m cần 1 URL đầy đủ (không phải đường dẫn tương đối) để rút gọn, nên
# BẮT BUỘC phải set biến môi trường PUBLIC_BASE_URL sau khi có domain thật -
# xem HUONG_DAN_TRIEN_KHAI.md.
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://127.0.0.1:5000")

# Giới hạn dung lượng file upload (tính bằng byte). Chỉnh theo nhu cầu/hosting.
MAX_UPLOAD_SIZE = 80 * 1024 * 1024  # 80MB

# Tự dọn job cũ sau bao lâu (giây) - tránh đầy ổ đĩa server theo thời gian
JOB_MAX_AGE_SECONDS = 2 * 60 * 60  # 2 tiếng

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_SIZE
# QUAN TRỌNG: đổi secret key này thành 1 chuỗi ngẫu nhiên riêng của m trước
# khi đưa lên server thật (dùng biến môi trường, đừng ghi thẳng vào code).
app.secret_key = os.environ.get("SECRET_KEY", "doi-secret-key-nay-truoc-khi-len-production")

# ------------------------------------------------------------------------------
# Trạng thái các job dịch đang chạy - lưu trong bộ nhớ (đủ dùng cho quy mô nhỏ/
# vừa, 1 tiến trình). Nếu sau này chạy nhiều worker process cùng lúc (gunicorn
# -w nhiều hơn 1) thì phải đổi sang lưu ở Redis/DB chung, vì mỗi worker có bộ
# nhớ riêng, không thấy job của worker khác.
# ------------------------------------------------------------------------------
jobs = {}
jobs_lock = threading.Lock()


def run_translation_job(job_id, input_path: Path, original_filename: str):
    """Chạy trong thread riêng - dịch xong thì cập nhật trạng thái job."""
    try:
        dich.process_addon(str(input_path))
        output_path = input_path.parent / f"[VietHoa]_{input_path.name}"
        if output_path.exists():
            real_download_url = f"{PUBLIC_BASE_URL}/download/{job_id}"
            shortlink = None
            shortlink_error = None
            try:
                shortlink = link4m.make_double_shortlink(real_download_url)
            except link4m.ShortenError as e:
                # Link4m lỗi/chưa cấu hình -> vẫn cho tải trực tiếp, không
                # chặn người dùng chỉ vì lỗi rút gọn link. Ghi log để m biết
                # mà kiểm tra lại API token/cấu hình.
                shortlink_error = str(e)
                print(f"[!] Link4m lỗi, dùng link tải trực tiếp thay thế: {shortlink_error}")

            with jobs_lock:
                jobs[job_id]["status"] = "done"
                jobs[job_id]["output_path"] = str(output_path)
                jobs[job_id]["shortlink"] = shortlink
                jobs[job_id]["shortlink_error"] = shortlink_error
        else:
            with jobs_lock:
                jobs[job_id]["status"] = "error"
                jobs[job_id]["error"] = "Không tạo được file kết quả (không rõ nguyên nhân)."
    except Exception as e:
        traceback.print_exc()
        with jobs_lock:
            jobs[job_id]["status"] = "error"
            jobs[job_id]["error"] = str(e)


def cleanup_old_jobs_loop():
    """Chạy nền vĩnh viễn - dọn job + file cũ để không đầy ổ đĩa server."""
    while True:
        time.sleep(600)  # 10 phút / lần
        cutoff = time.time() - JOB_MAX_AGE_SECONDS
        with jobs_lock:
            old_ids = [jid for jid, j in jobs.items() if j.get("created", 0) < cutoff]
            for jid in old_ids:
                jobs.pop(jid, None)
        for jid in old_ids:
            shutil.rmtree(WORK_DIR / jid, ignore_errors=True)


threading.Thread(target=cleanup_old_jobs_loop, daemon=True).start()


@app.route("/", methods=["GET"])
def index():
    return render_template("index.html", accepted_extensions=dich.ACCEPTED_INPUT_EXTENSIONS)


@app.route("/translate", methods=["POST"])
def translate():
    uploaded = request.files.get("addon_file")
    if not uploaded or uploaded.filename == "":
        flash("Chưa chọn file nào cả.")
        return redirect(url_for("index"))

    filename = uploaded.filename
    ext = os.path.splitext(filename)[1].lower()
    if ext not in dich.ACCEPTED_INPUT_EXTENSIONS:
        flash(f'Định dạng "{ext}" không được hỗ trợ. Chỉ nhận: {", ".join(dich.ACCEPTED_INPUT_EXTENSIONS)}')
        return redirect(url_for("index"))

    # Mỗi lượt dịch xử lý trong 1 thư mục riêng (job_id ngẫu nhiên) để nhiều
    # người dùng cùng lúc không đụng độ / ghi đè file của nhau.
    job_id = uuid.uuid4().hex
    job_dir = WORK_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    input_path = job_dir / filename
    uploaded.save(input_path)

    with jobs_lock:
        jobs[job_id] = {
            "status": "processing",
            "original_name": filename,
            "created": time.time(),
        }

    thread = threading.Thread(
        target=run_translation_job,
        args=(job_id, input_path, filename),
        daemon=True,
    )
    thread.start()

    return redirect(url_for("processing", job_id=job_id))


@app.route("/processing/<job_id>")
def processing(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        flash("Không tìm thấy phiên dịch này (có thể đã hết hạn).")
        return redirect(url_for("index"))
    return render_template("processing.html", job_id=job_id, job=job)


@app.route("/api/status/<job_id>")
def api_status(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        return jsonify({"status": "not_found"}), 404
    return jsonify({
        "status": job["status"],
        "error": job.get("error"),
    })


@app.route("/ready/<job_id>")
def ready(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job or job.get("status") != "done":
        flash("Phiên dịch chưa xong hoặc đã hết hạn.")
        return redirect(url_for("index"))
    return render_template(
        "ready.html",
        job_id=job_id,
        original_name=job["original_name"],
        shortlink=job.get("shortlink"),
        shortlink_error=job.get("shortlink_error"),
    )


@app.route("/download/<job_id>")
def download(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job or job.get("status") != "done":
        abort(404)
    output_path = job["output_path"]
    if not os.path.exists(output_path):
        abort(404)
    download_name = f"[VietHoa]_{job['original_name']}"
    return send_file(output_path, as_attachment=True, download_name=download_name)


@app.errorhandler(413)
def too_large(e):
    flash(f"File quá lớn (giới hạn {MAX_UPLOAD_SIZE // (1024*1024)}MB).")
    return redirect(url_for("index"))


if __name__ == "__main__":
    # CHỈ dùng để test ở máy m. Khi triển khai thật, dùng gunicorn (xem
    # HUONG_DAN_TRIEN_KHAI.md), đừng chạy app.run() trên server thật.
    app.run(debug=True, host="127.0.0.1", port=5000)
