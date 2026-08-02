import os
import sys
import zipfile
import shutil
import re
import json
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from deep_translator import GoogleTranslator

# ==============================================================================
# CẤU HÌNH THƯƠNG HIỆU & TỪ ĐIỂN
# ==============================================================================
TAG_THUONG_HIEU = " [Việt Hóa - Tienes Gaming]"
# Đặt lên ĐẦU mô tả thay vì cuối: mô tả dài dễ bị Minecraft cắt bớt phần đuôi
# (giới hạn độ dài của header.description), nên để credit ở cuối rất dễ mất.
MO_TA_THUONG_HIEU = "[Việt hóa: Tienes Gaming - tienesgaming.site] "

TULIEN_CUSTOM = {
    "Creeper": "Creeper",
    "Stand": "Stand",
    "Titan": "Titan",
    "Pilot": "Pilot",
    "SADDLE IT": "CƯỠI NÓ",
    "Saddle it": "Cưỡi nó"
}

SAFE_UI_KEYS = {
    "text", "title", "subtitle", "dialogue",
    "hover_text", "action_name", "button_name",
    "pages", "message", "caption", "rawtext",
    "interact_text"
}

BLACKLIST_DIRS = [
    "/models/", "/render_controllers/", "/animations/",
    "/animation_controllers/", "/particles/", "/materials/",
    "/attachables/", "/textures/"
]

# Các "gợi ý ngữ cảnh" cho biết dòng code đang gọi 1 hàm hiển thị nội dung
# cho người chơi thấy (chat, actionbar, form UI...). Chỉ khi có 1 trong các
# gợi ý này (hoặc câu văn thật sự rõ ràng) thì mới dịch chuỗi trong dòng đó.
JS_DISPLAY_CALL_HINTS = (
    "sendMessage", "setActionBar", "onScreenDisplay", "setTitle", "setSubtitle",
    ".title(", ".body(", ".button(", ".label(", ".textField(",
    ".dropdown(", ".slider(", ".toggle(", "showForm", "ActionFormData",
    "MessageFormData", "ModalFormData"
)

# Các "toán tử/ ngữ cảnh mã nguồn" đứng ngay trước chuỗi -> gần như chắc chắn
# đây là so sánh logic / key định danh, KHÔNG PHẢI văn bản hiển thị -> bỏ qua.
CODE_CONTEXT_OPERATORS = (
    "===", "!==", "==", "!=", "=>", "typeof", "case", "instanceof",
    ".includes(", ".startsWith(", ".endsWith(", ".split(", ".replace(",
    ".match(", ".indexOf(", "["
)

# Tên field/khoá được xem là "an toàn để dịch" khi xuất hiện dạng { key: "..." }
DISPLAY_KEY_NAMES = (
    "title", "body", "text", "message", "label", "subtitle",
    "button", "placeholder", "content", "description"
)

# Các từ khóa lệnh Minecraft KHÔNG BAO GIỜ được dịch nguyên văn (lệnh điều
# khiển game, không phải văn bản hiển thị) - vd "playanimation @s
# animation.shuman.sprint" hay "camera @s fov_set ${targetFov}" có nhiều từ
# cách nhau bằng khoảng trắng nên trước đây bị ngưỡng "câu >=3 từ" đánh lừa,
# tưởng là câu văn thật rồi đem dịch, làm hỏng toàn bộ lệnh -> addon lỗi.
RAW_COMMAND_KEYWORDS = {
    "playanimation", "camera", "effect", "execute", "fill", "playsound",
    "particle", "testfor", "replaceitem", "setblock", "summon", "kill",
    "spawnpoint", "gamemode", "difficulty", "weather", "time", "xp",
    "enchant", "clone", "fog", "stopsound", "camerashake", "damage",
    "scoreboard", "tag", "event", "function", "schedule", "structure",
    "teleport", "tp", "give", "clear", "gamerule", "spreadplayers",
    "playanim", "ride", "damage_camera",
}

# Các lệnh Minecraft có 1 phần NỘI DUNG HIỂN THỊ cho người chơi ở cuối câu
# (vd "title @s actionbar Chào mừng bạn") - phần lệnh phía trước tuyệt đối
# không đụng vào, chỉ dịch phần chữ hiển thị phía sau (dùng lại đúng logic
# process_command_string() vốn đang áp dụng cho .mcfunction).
DISPLAY_COMMAND_KEYWORDS = {"title", "titleraw", "tellraw", "say", "msg", "w", "tell"}


def get_minecraft_command_kind(text):
    """Trả về 'raw' nếu chuỗi giống 1 lệnh Minecraft không nên dịch nguyên văn,
    'display' nếu là lệnh dạng hiển thị văn bản (chỉ dịch phần nội dung phía
    sau lệnh), hoặc None nếu không giống lệnh Minecraft nào cả."""
    if not isinstance(text, str):
        return None
    t = text.strip()
    if not t:
        return None
    first_word = t.split()[0].lower().lstrip('/')
    if first_word in DISPLAY_COMMAND_KEYWORDS:
        return 'display'
    if first_word in RAW_COMMAND_KEYWORDS:
        return 'raw'
    # có selector người chơi/thực thể (@s, @a, @e, @p, @r) -> gần như chắc
    # chắn là lệnh, không phải câu văn
    if re.search(r'@[saeprSAEPR]\b', t):
        return 'raw'
    # có tọa độ tương đối/hướng nhìn (~ hoặc ^) đứng riêng lẻ -> lệnh
    if re.search(r'(?:^|\s)[~^][\d.\-]*(?:\s|$)', t):
        return 'raw'
    return None


# Các loại file mà tool chấp nhận làm đầu vào khi kéo-thả vào .bat
ACCEPTED_INPUT_EXTENSIONS = ('.mcaddon', '.mcpack', '.mcworld', '.mctemplate', '.zip')

# Các loại archive được coi là "addon/pack lồng bên trong" 1 container khác
# (kiểu modpack chứa sẵn nhiều .mcaddon/.mcpack/.mcworld con). Cố tình KHÔNG
# gồm .zip ở đây vì zip lồng bên trong không chắc chắn là 1 pack Minecraft.
NESTED_ADDON_EXTENSIONS = ('.mcaddon', '.mcpack', '.mcworld', '.mctemplate')
# ==============================================================================

# ------------------------------------------------------------------------------
# QUAN TRỌNG: GoogleTranslator của thư viện deep_translator lưu tham số request
# (bao gồm text cần dịch) vào 1 dict DÙNG CHUNG trên chính đối tượng
# (self._url_params). Nếu nhiều luồng (ThreadPoolExecutor) cùng gọi
# translator.translate() trên CÙNG 1 instance, luồng này có thể ghi đè text
# của luồng kia ngay trước khi request được gửi đi -> nhận nhầm kết quả dịch
# của 1 chuỗi hoàn toàn khác rồi gán vào field đang xử lý (đây chính là
# nguyên nhân description/tên item bị tráo đổi lung tung, addon lỗi tứ tung).
# Fix: mỗi thread có 1 instance GoogleTranslator RIÊNG (thread-local), không
# bao giờ share chung 1 object giữa các luồng nữa.
# ------------------------------------------------------------------------------
_thread_local = threading.local()


def get_translator():
    if not hasattr(_thread_local, "translator"):
        _thread_local.translator = GoogleTranslator(source='auto', target='vi')
    return _thread_local.translator

# ------------------------------------------------------------------------------
# Theo dõi các "loc key" (khóa dịch) mà manifest.json dùng cho name/description,
# vd header.name = "pack.name" thay vì ghi thẳng tên addon. Nếu đây là loc key,
# TUYỆT ĐỐI không được sửa/ghép chữ vào field đó trong manifest.json, vì sẽ làm
# chuỗi không còn khớp với key trong file .lang -> Minecraft mất khả năng tra
# cứu bản dịch và hiển thị ngay chuỗi bị hỏng ra màn hình chọn addon.
# Việc gắn tag thương hiệu / dịch nội dung thật sự sẽ dồn hết vào file .lang.
# Các set này được reset mỗi khi bắt đầu xử lý 1 file .mcaddon mới.
# ------------------------------------------------------------------------------
CURRENT_NAME_LOC_KEYS = set()
CURRENT_DESC_LOC_KEYS = set()


def is_loc_key(value):
    """Nhận diện chuỗi kiểu 'pack.name', 'item.foo.name' - tức là 1 KHÓA tham
    chiếu tới file .lang, không phải văn bản thật."""
    if not isinstance(value, str):
        return False
    v = value.strip()
    return bool(re.match(r'^[a-zA-Z0-9_]+(\.[a-zA-Z0-9_]+)+$', v))


def apply_custom_dict(text):
    for k, v in TULIEN_CUSTOM.items():
        text = re.sub(r'\b' + re.escape(k) + r'\b', v, text, flags=re.IGNORECASE)
    return text


def strip_json_comments(json_string):
    """Xóa comment kiểu // và /* */ (JSON5-style, addon hay dùng). QUAN
    TRỌNG: phải bỏ qua mọi thứ nằm TRONG chuỗi JSON - nếu không, 1 URL như
    "https://addonsmaker.com/" sẽ bị hiểu nhầm "//" là bắt đầu comment, cắt
    phăng luôn phần còn lại của dòng (kể cả dấu " đóng chuỗi), gây lỗi
    "Unterminated string". Đây từng là nguyên nhân gốc khiến RẤT NHIỀU
    manifest.json (hầu như file nào cũng có ít nhất 1 URL) bị bỏ qua hoàn
    toàn từ trước tới giờ, dù cú pháp JSON gốc hoàn toàn hợp lệ."""
    result = []
    i, n = 0, len(json_string)
    in_string = False
    while i < n:
        ch = json_string[i]
        if in_string:
            result.append(ch)
            if ch == '\\' and i + 1 < n:
                result.append(json_string[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            result.append(ch)
            i += 1
            continue
        if ch == '/' and i + 1 < n and json_string[i + 1] == '/':
            j = json_string.find('\n', i)
            i = n if j == -1 else j
            continue
        if ch == '/' and i + 1 < n and json_string[i + 1] == '*':
            j = json_string.find('*/', i + 2)
            i = n if j == -1 else j + 2
            continue
        result.append(ch)
        i += 1
    return ''.join(result)


def strip_trailing_commas(json_string):
    """Xóa dấu phẩy thừa trước } hoặc ] - lỗi cú pháp CỰC KỲ phổ biến trong
    JSON của addon Minecraft do người dùng tự chỉnh tay hoặc dùng editor
    không chuẩn. json.loads() chuẩn sẽ báo lỗi ngay khi gặp dấu phẩy thừa."""
    return re.sub(r',(\s*[}\]])', r'\1', json_string)


def robust_json_loads(text):
    """Cố parse JSON theo nhiều mức khoan dung tăng dần, vì file JSON trong
    addon Minecraft rất hay bị lỗi "gần đúng" (không phải JSON hỏng thật sự):
      1) Parse chuẩn
      2) Cho phép ký tự điều khiển thô trong chuỗi (vd dấu xuống dòng thật
         chưa escape thành \\n) - lỗi "Invalid control character" hay gặp
      3) Xóa dấu phẩy thừa trước } hoặc ]
      4) Kết hợp cả 2 cách trên
    Chỉ khi TẤT CẢ đều thất bại mới ném lỗi ra ngoài (khi đó file sẽ bị bỏ
    qua, giữ nguyên bản gốc - an toàn, không đoán mò/sửa bừa nội dung)."""
    last_err = None
    for attempt_text, kwargs in (
        (text, {}),
        (text, {"strict": False}),
        (strip_trailing_commas(text), {}),
        (strip_trailing_commas(text), {"strict": False}),
    ):
        try:
            return json.loads(attempt_text, **kwargs)
        except Exception as e:
            last_err = e
    raise last_err


COLOR_CODE_PATTERN = re.compile(r'§[0-9a-fk-orA-FK-OR]')


def _call_translator(text):
    """Gọi engine dịch thật sự cho 1 đoạn text THUẦN (không còn mã màu)."""
    if not text.strip() or len(text) < 2:
        return text
    try:
        cleaned = apply_custom_dict(text)
        translated = get_translator().translate(cleaned)
        time.sleep(0.03)
        return translated if translated else text
    except Exception:
        return text


def translate_string(text):
    if not isinstance(text, str) or not text.strip() or len(text) < 2:
        return text

    # Chống dịch mã định danh hệ thống kiểu "action.interact.mount"
    if re.match(r'^[a-zA-Z0-9_]+\.[a-zA-Z0-9_.]+$', text.strip()):
        return text

    # Chống dịch định danh có namespace kiểu "minecraft:zombie.hurt"
    if re.match(r'^[a-zA-Z0-9_]+:[a-zA-Z0-9_.]+$', text.strip()):
        return text

    # Tách mã màu/định dạng Bedrock (§l, §o, §4, §r...) ra khỏi nội dung
    # TRƯỚC KHI gửi đi dịch. Rất nhiều tên item/tin nhắn chat dùng nhiều mã
    # màu xen giữa chữ (vd "§l§o§dJuggler §4Majin Energi Barroge") - gửi
    # nguyên cả mã màu lẫn chữ khiến Google Translate bị rối, thường trả về
    # gần như y nguyên bản gốc (tưởng như "không dịch được"). Dịch riêng
    # từng đoạn chữ thuần, rồi ghép mã màu lại đúng vị trí cũ.
    if COLOR_CODE_PATTERN.search(text):
        parts = COLOR_CODE_PATTERN.split(text)
        codes = COLOR_CODE_PATTERN.findall(text)
        rebuilt = []
        for i, part in enumerate(parts):
            rebuilt.append(_call_translator(part) if part else part)
            if i < len(codes):
                rebuilt.append(codes[i])
        return ''.join(rebuilt)

    return _call_translator(text)


def is_js_display_text(text):
    """Chuỗi này CÓ VẺ là câu văn hiển thị cho người chơi hay không.
    Đây chỉ là kiểm tra HÌNH THỨC của chuỗi (không quan tâm ngữ cảnh dòng code
    xung quanh - phần đó do is_code_context() và JS_DISPLAY_CALL_HINTS lo)."""
    if not isinstance(text, str):
        return False
    t = text.strip()
    if len(t) < 2:
        return False

    if t.startswith(("minecraft:", "slot.", "geometry.", "animation.", "event:",
                      "textures/", "http://", "https://", "@")):
        return False
    if t.endswith((".png", ".json", ".js", ".ts", ".ogg", ".wav", ".geo",
                   ".lang", ".mcfunction")):
        return False

    # Chứa ký tự đặc trưng của code (object/biến nội suy) -> không phải văn bản
    # thuần. LƯU Ý: KHÔNG chặn dấu [ ] ở đây nữa - chat/actionbar thật rất hay
    # dùng tag kiểu "[ORIGIN] ...", "[!] ...", "[Server] ..." ở đầu câu, trước
    # đây bị hiểu nhầm là cú pháp mảng JS nên bỏ qua không dịch những dòng này.
    if re.search(r'[{}$`]', t):
        return False

    # Không có khoảng trắng => 1 token đơn (biến, tên hàm, id, key...) -> bỏ qua
    if ' ' not in t:
        return False

    # Toàn bộ chỉ gồm ký tự định danh/đường dẫn (a-z, 0-9, _, ., :, /, -) dù có
    # khoảng trắng (vd: "some_key.other_key another_key") vẫn không phải câu văn thật
    if re.match(r'^[a-zA-Z0-9_.:/\\-]+(\s[a-zA-Z0-9_.:/\\-]+)*$', t) and not re.search(r'[A-Z][a-z]', t):
        # cho phép lọt qua nếu có ít nhất 1 từ viết hoa-thường kiểu tên riêng/câu văn
        # (vd "Hello world" vẫn nên được coi là văn bản)
        pass

    if not re.search(r'[a-zA-Z]', t):
        return False

    return True


def is_strong_natural_language(text):
    """Chuỗi có từ 3 từ trở lên -> tín hiệu mạnh đây là câu văn thật sự,
    đủ để dịch ngay cả khi không tìm thấy ngữ cảnh hàm hiển thị nào."""
    t = text.strip()
    return t.count(' ') >= 2 and re.search(r'[a-zA-Z]', t) is not None


def is_code_context(line, pos):
    """Kiểm tra đoạn code ngay TRƯỚC vị trí bắt đầu chuỗi (pos) trên cùng 1 dòng.
    Nếu là so sánh logic (===, ==...), toán tử JS, hoặc là value của 1 key
    không nằm trong danh sách hiển thị (DISPLAY_KEY_NAMES) -> coi là ngữ cảnh
    mã nguồn, KHÔNG được dịch."""
    before = line[:pos].rstrip()

    for op in CODE_CONTEXT_OPERATORS:
        if before.endswith(op):
            return True

    if before.endswith(':'):
        key_match = re.search(r'([a-zA-Z_$][a-zA-Z0-9_$]*)\s*:$', before)
        if key_match:
            key = key_match.group(1).lower()
            if key not in DISPLAY_KEY_NAMES:
                return True
        else:
            # dấu ":" không rõ key phía trước (vd ternary) -> an toàn là bỏ qua
            return True

    return False


# Nhận diện dòng trong bảng i18n tự chế của addon, dạng:
#   en_US: '...',   hoặc   'en_US': "...",
# Chỉ xử lý đúng dòng en_US (ngôn ngữ mặc định/fallback phổ biến nhất cho
# mọi hệ thống i18n tự viết) - không đụng vào es_MX/pt_BR/vi_VN... vì đó là
# bản dịch của ngôn ngữ khác, không phải nội dung cần Việt hóa ở đây.
EN_US_LOCALE_LINE_RE = re.compile(r"""^(\s*['"]?en_US['"]?\s*:\s*)(['"])((?:\\.|(?!\2).)*)(\2)(.*)$""")


def translate_locale_placeholder_string(text):
    """Dịch chuỗi trong bảng i18n tự chế, có placeholder kiểu {tên_bien}
    (khác cú pháp ${...} của JS thường) - giữ nguyên placeholder y hệt vị
    trí cũ, chỉ dịch phần chữ xung quanh (translate_string tự lo tách mã
    màu §x ở bên trong)."""
    parts = re.split(r'(\{[a-zA-Z0-9_]+\})', text)
    return ''.join(
        part if re.match(r'^\{[a-zA-Z0-9_]+\}$', part) else translate_string(part)
        for part in parts
    )


def process_js_line(line):
    stripped = line.strip()
    if stripped.startswith('//'):
        return line

    m_locale = EN_US_LOCALE_LINE_RE.match(line)
    if m_locale:
        lead, q, content, _q2, tail = m_locale.groups()
        translated = translate_locale_placeholder_string(content)
        return f"{lead}{q}{translated}{q}{tail}"

    has_display_context = any(hint in line for hint in JS_DISPLAY_CALL_HINTS)

    def replace_template(match):
        content = match.group(1)
        if is_code_context(line, match.start()):
            return match.group(0)
        parts = re.split(r'(\$\{[^}]+\})', content)
        new_parts = []
        for part in parts:
            if part.startswith('${') and part.endswith('}'):
                new_parts.append(part)
                continue
            kind = get_minecraft_command_kind(part)
            if kind == 'raw':
                # Lệnh Minecraft thuần (playanimation, camera, execute...) ->
                # tuyệt đối không dịch, giữ nguyên 100%.
                new_parts.append(part)
            elif kind == 'display':
                # Lệnh dạng title/tellraw/say... -> chỉ dịch phần nội dung
                # hiển thị phía sau lệnh, giữ nguyên phần cú pháp lệnh.
                new_parts.append(process_command_string(part))
            elif is_js_display_text(part) and (has_display_context or is_strong_natural_language(part)):
                new_parts.append(translate_string(part))
            else:
                new_parts.append(part)
        return f"`{''.join(new_parts)}`"

    line = re.sub(r'`([^`]*)`', replace_template, line)

    def replace_quoted(match):
        q = match.group(1)
        content = match.group(2)
        if is_code_context(line, match.start()):
            return match.group(0)
        kind = get_minecraft_command_kind(content)
        if kind == 'raw':
            return match.group(0)
        if kind == 'display':
            return f'{q}{process_command_string(content)}{q}'
        if is_js_display_text(content) and (has_display_context or is_strong_natural_language(content)):
            return f'{q}{translate_string(content)}{q}'
        return match.group(0)

    # (["']) ... không chứa chính dấu nháy đó ... \1
    line = re.sub(r'(["\'])((?:(?!\1).)*)\1', replace_quoted, line)
    return line


def safe_translate_js_code(code_content):
    lines = code_content.split('\n')
    new_lines = [process_js_line(line) for line in lines]
    return '\n'.join(new_lines)


def translate_rawtext_json(data):
    """Dịch đệ quy các field "text" bên trong cấu trúc JSON rawtext của lệnh
    tellraw/title/titleraw (vd {"rawtext":[{"text":"..."},{"translate":"..."}]}).
    KHÔNG đụng vào các key khác như "translate" (khóa dịch hệ thống),
    "score", "selector" - chỉ "text" là nội dung hiển thị thuần túy."""
    if isinstance(data, dict):
        new_d = {}
        for k, v in data.items():
            if k == "text" and isinstance(v, str):
                new_d[k] = translate_string(v)
            else:
                new_d[k] = translate_rawtext_json(v)
        return new_d
    elif isinstance(data, list):
        return [translate_rawtext_json(x) for x in data]
    return data


def process_command_string(cmd):
    if not isinstance(cmd, str):
        return cmd

    # Tách riêng dấu xuống dòng ở cuối (\n, \r\n) trước khi xử lý, rồi ghép
    # lại nguyên vẹn sau cùng - tránh làm mất newline khiến nhiều dòng lệnh
    # trong file .mcfunction bị dính liền thành 1 dòng vô nghĩa.
    line_ending = ''
    body = cmd
    m_end = re.search(r'(\r\n|\r|\n)$', cmd)
    if m_end:
        line_ending = m_end.group(1)
        body = cmd[:m_end.start()]

    if body.strip().startswith(('/tag', 'tag', '/event', 'event', '/scoreboard', 'scoreboard', '/execute', 'execute')):
        return cmd

    match = re.match(r'^(/?(?:title|titleraw|tellraw|say|msg|w|tell)\s+@[a-zA-Z0-9_]+\s*(?:title|subtitle|actionbar)?\s+)(.+)$', body, re.IGNORECASE)
    if match:
        prefix = match.group(1)
        text_part = match.group(2)

        if text_part.startswith('{'):
            # Định dạng JSON rawtext (rất phổ biến để hiện chữ nhiều màu) -
            # TRƯỚC ĐÂY bị bỏ qua hoàn toàn, không dịch gì cả. Giờ cố parse
            # và dịch riêng từng field "text" bên trong, giữ nguyên cấu trúc
            # JSON/màu sắc/"translate" key khác.
            try:
                json_data = robust_json_loads(text_part)
                translated_json = translate_rawtext_json(json_data)
                new_json_str = json.dumps(translated_json, ensure_ascii=False)
                return f"{prefix}{new_json_str}{line_ending}"
            except Exception:
                return cmd  # parse lỗi -> an toàn giữ nguyên, không đoán mò
        else:
            return f"{prefix}{translate_string(text_part)}{line_ending}"

    return cmd


def process_json_obj(data, is_manifest=False):
    if isinstance(data, dict):
        new_dict = {}
        for key, value in data.items():
            if is_manifest and key == "name" and isinstance(value, str):
                if is_loc_key(value):
                    # Đây là khóa trỏ tới file .lang -> giữ nguyên, không đụng vào
                    new_dict[key] = value
                else:
                    new_dict[key] = value + TAG_THUONG_HIEU if TAG_THUONG_HIEU not in value else value
            elif is_manifest and key == "description" and isinstance(value, str):
                if is_loc_key(value):
                    new_dict[key] = value
                else:
                    new_dict[key] = MO_TA_THUONG_HIEU + translate_string(value) if MO_TA_THUONG_HIEU not in value else value

            elif key == "pages":
                if isinstance(value, list):
                    new_dict[key] = [translate_string(p) if isinstance(p, str) else p for p in value]
                elif isinstance(value, str):
                    new_dict[key] = translate_string(value)
                else:
                    new_dict[key] = value

            elif key in ("command", "commands"):
                if isinstance(value, list):
                    new_dict[key] = [process_command_string(c) if isinstance(c, str) else c for c in value]
                elif isinstance(value, str):
                    new_dict[key] = process_command_string(value)
                else:
                    new_dict[key] = value

            elif key in SAFE_UI_KEYS and isinstance(value, str):
                new_dict[key] = translate_string(value)

            elif key == "minecraft:display_name" and isinstance(value, dict):
                # Format tên item mới của Bedrock: { "value": "Tên item" }.
                # "value" là tên field cực kỳ phổ biến ở khắp nơi trong JSON
                # của Minecraft (numeric, boolean, molang...) nên KHÔNG được
                # thêm "value" vào SAFE_UI_KEYS chung - sẽ phá nát component
                # khác. Chỉ dịch "value" khi nó nằm trực tiếp bên trong
                # "minecraft:display_name" như thế này.
                inner = {}
                for k2, v2 in value.items():
                    if k2 == "value" and isinstance(v2, str):
                        inner[k2] = translate_string(v2)
                    else:
                        inner[k2] = process_json_obj(v2, is_manifest=is_manifest)
                new_dict[key] = inner

            elif key == "minecraft:lore" and isinstance(value, list):
                # Danh sách các dòng mô tả (lore) hiện dưới tên item khi hover.
                # Cùng dạng field hiển thị Bedrock mới như display_name ở trên,
                # trước đây cũng bị bỏ sót do không nằm trong SAFE_UI_KEYS.
                new_dict[key] = [
                    translate_string(v) if isinstance(v, str) else v for v in value
                ]

            else:
                new_dict[key] = process_json_obj(value, is_manifest=is_manifest)
        return new_dict

    elif isinstance(data, list):
        return [process_json_obj(item, is_manifest=is_manifest) for item in data]

    return data


def try_last_resort_manifest_patch(raw_text):
    """Phương án CUỐI CÙNG khi manifest.json hỏng nặng tới mức không parse
    được bằng JSON dù đã thử robust_json_loads (vd lỗi "Unterminated
    string" - 1 dấu " mở chuỗi nhưng không bao giờ đóng, không thể đoán an
    toàn cấu trúc thật của file). Thay vì bỏ qua hoàn toàn, vá TRỰC TIẾP
    bằng regex chỉ đúng field "name"/"description" ĐẦU TIÊN xuất hiện
    (thường là header.name/description), giữ nguyên 100% phần còn lại của
    file byte-for-byte. Trả về (đã_vá: bool, text_mới)."""
    changed = False
    text = raw_text

    def make_repl(is_desc):
        def repl(m):
            nonlocal changed
            prefix, val, suffix = m.group(1), m.group(2), m.group(3)
            if is_loc_key(val):
                return m.group(0)
            if is_desc:
                if MO_TA_THUONG_HIEU in val:
                    return m.group(0)
                changed = True
                return f'{prefix}{MO_TA_THUONG_HIEU}{val}{suffix}'
            else:
                if TAG_THUONG_HIEU in val:
                    return m.group(0)
                changed = True
                return f'{prefix}{val}{TAG_THUONG_HIEU}{suffix}'
        return repl

    name_re = re.compile(r'("name"\s*:\s*")((?:[^"\\]|\\.)*?)(")', re.DOTALL)
    text = name_re.sub(make_repl(False), text, count=1)

    desc_re = re.compile(r'("description"\s*:\s*")((?:[^"\\]|\\.)*?)(")', re.DOTALL)
    text = desc_re.sub(make_repl(True), text, count=1)

    return changed, text


# Giới hạn an toàn khi CHẠY NHƯ 1 DỊCH VỤ WEB CÔNG KHAI - người dùng có thể
# upload file .zip/.mcaddon BẤT KỲ, kể cả file cố tình chế để tấn công.
MAX_UNCOMPRESSED_SIZE = 500 * 1024 * 1024   # tổng dung lượng sau giải nén, tối đa 500MB
MAX_FILE_COUNT = 20000                       # số lượng file bên trong 1 archive


def safe_extract_zip(zip_path, dest_dir):
    """Giải nén 1 file zip AN TOÀN - bắt buộc dùng thay cho zf.extractall()
    thẳng khi xử lý file do người dùng ngoài tự upload lên (web public):
    1) Chống "zip-slip": chặn entry có tên dạng "../../etc/xxx" hoặc absolute
       path có thể ghi đè ra NGOÀI thư mục đích.
    2) Chống "zip bomb": giới hạn tổng dung lượng giải nén và số lượng file,
       tránh 1 file zip nhỏ xíu nhưng giải nén ra hàng chục GB làm sập server."""
    dest_dir = os.path.abspath(dest_dir)
    with zipfile.ZipFile(zip_path, 'r') as zf:
        infos = zf.infolist()
        if len(infos) > MAX_FILE_COUNT:
            raise ValueError(f"File nén có quá nhiều file bên trong ({len(infos)}), vượt giới hạn an toàn.")

        total_size = 0
        for info in infos:
            total_size += info.file_size
            if total_size > MAX_UNCOMPRESSED_SIZE:
                raise ValueError("Dung lượng sau khi giải nén vượt quá giới hạn an toàn (nghi ngờ zip bomb).")

            target_path = os.path.abspath(os.path.join(dest_dir, info.filename))
            if not (target_path == dest_dir or target_path.startswith(dest_dir + os.sep)):
                raise ValueError(f"Phát hiện đường dẫn bất thường trong file nén (zip-slip): {info.filename!r}")

        zf.extractall(dest_dir)


def process_single_file(file_path):
    file_name = os.path.basename(file_path).lower()

    if file_path.endswith('.json'):
        try:
            with open(file_path, 'r', encoding='utf-8-sig') as f:
                raw_data = f.read()
            if not raw_data.strip():
                return  # file rỗng (0 byte hoặc chỉ khoảng trắng) -> không có gì để dịch
            clean_json = strip_json_comments(raw_data)
            if not clean_json.strip():
                return
            data = robust_json_loads(clean_json)

            is_manifest = (file_name == 'manifest.json')
            processed_data = process_json_obj(data, is_manifest=is_manifest)

            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(processed_data, f, ensure_ascii=False, indent=2)
        except json.JSONDecodeError as e:
            problem_line = "?"
            try:
                problem_line = raw_data.splitlines()[e.lineno - 1]
            except Exception:
                pass

            patched = False
            if file_name == 'manifest.json':
                try:
                    changed, patched_text = try_last_resort_manifest_patch(raw_data)
                    if changed:
                        with open(file_path, 'w', encoding='utf-8') as f:
                            f.write(patched_text)
                        print(f"   [!] manifest.json lỗi cú pháp JSON ({e}) - đã vá tạm tên/mô tả bằng regex trực tiếp, phần còn lại giữ nguyên.")
                        patched = True
                except Exception:
                    pass

            if not patched:
                print(f"   [!] Bỏ qua JSON lỗi {file_name}: {e}")
                print(f"       Nội dung dòng {e.lineno}: {problem_line!r}")
        except Exception as e:
            print(f"   [!] Bỏ qua JSON lỗi {file_name}: {e}")

    elif file_path.endswith('.lang'):
        try:
            with open(file_path, 'r', encoding='utf-8-sig') as f:
                lines = f.readlines()
            new_lines = []
            for line in lines:
                if '=' in line and not line.strip().startswith('##'):
                    k, v = line.split('=', 1)
                    k_clean = k.strip()
                    translated_v = translate_string(v.strip())

                    if k_clean in CURRENT_NAME_LOC_KEYS and TAG_THUONG_HIEU not in translated_v:
                        translated_v = translated_v + TAG_THUONG_HIEU
                    if k_clean in CURRENT_DESC_LOC_KEYS and MO_TA_THUONG_HIEU not in translated_v:
                        translated_v = MO_TA_THUONG_HIEU + translated_v

                    line = f"{k}={translated_v}\n"
                new_lines.append(line)
            with open(file_path, 'w', encoding='utf-8') as f:
                f.writelines(new_lines)
        except Exception as e:
            print(f"   [!] Bỏ qua .lang lỗi {file_name}: {e}")

    elif file_path.endswith(('.js', '.ts')):
        try:
            with open(file_path, 'r', encoding='utf-8-sig') as f:
                code_content = f.read()

            updated_code = safe_translate_js_code(code_content)

            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(updated_code)
        except Exception as e:
            print(f"   [!] Bỏ qua JS/TS lỗi {file_name}: {e}")

    elif file_path.endswith('.mcfunction'):
        try:
            with open(file_path, 'r', encoding='utf-8-sig') as f:
                lines = f.readlines()
            new_lines = []
            for line in lines:
                if not line.strip().startswith('#'):
                    line = process_command_string(line)
                new_lines.append(line)
            with open(file_path, 'w', encoding='utf-8') as f:
                f.writelines(new_lines)
        except Exception as e:
            print(f"   [!] Bỏ qua .mcfunction lỗi {file_name}: {e}")


def scan_manifest_loc_keys(temp_dir):
    """Quét mọi manifest.json trong addon (có thể có nhiều: behavior pack +
    resource pack) để lấy ra các loc key đang được dùng cho name/description,
    trước khi xử lý bất kỳ file nào khác."""
    name_keys, desc_keys = set(), set()
    for root, dirs, files in os.walk(temp_dir):
        for file in files:
            if file.lower() != 'manifest.json':
                continue
            mpath = os.path.join(root, file)
            try:
                with open(mpath, 'r', encoding='utf-8-sig') as f:
                    raw = f.read()
                data = robust_json_loads(strip_json_comments(raw))
                header = data.get('header', {})
                name_val = header.get('name')
                desc_val = header.get('description')
                if is_loc_key(name_val):
                    name_keys.add(name_val.strip())
                if is_loc_key(desc_val):
                    desc_keys.add(desc_val.strip())
            except Exception:
                pass
    return name_keys, desc_keys


def ensure_vi_locale(temp_dir):
    """Đảm bảo texts/languages.json có khai báo vi_VN và có sẵn texts/vi_VN.lang
    (copy từ 1 file .lang đã dịch), để client để ngôn ngữ Tiếng Việt chắc chắn
    load được bản dịch thay vì rơi về hiển thị loc key thô."""
    for root, dirs, files in os.walk(temp_dir):
        if os.path.basename(root).lower() != 'texts':
            continue

        lang_json_path = os.path.join(root, 'languages.json')
        langs = []
        if os.path.exists(lang_json_path):
            try:
                with open(lang_json_path, 'r', encoding='utf-8-sig') as f:
                    langs = json.load(f)
                if not isinstance(langs, list):
                    langs = []
            except Exception:
                langs = []
        if 'vi_VN' not in langs:
            langs.append('vi_VN')
        try:
            with open(lang_json_path, 'w', encoding='utf-8') as f:
                json.dump(langs, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

        vi_path = os.path.join(root, 'vi_VN.lang')
        if not os.path.exists(vi_path):
            source_lang = os.path.join(root, 'en_US.lang')
            if not os.path.exists(source_lang):
                candidates = [f for f in files if f.lower().endswith('.lang')]
                source_lang = os.path.join(root, candidates[0]) if candidates else None
            if source_lang and os.path.exists(source_lang):
                try:
                    shutil.copyfile(source_lang, vi_path)
                except Exception:
                    pass


def translate_pack_folder(folder_dir):
    """Dịch toàn bộ nội dung addon/pack đã giải nén nằm trong folder_dir.

    Hàm này tự đệ quy để xử lý được 2 trường hợp mở rộng:
    1) MODPACK: bên trong 1 file lại chứa nhiều .mcaddon/.mcpack/.mcworld/
       .mctemplate con khác (mỗi cái là 1 addon riêng). Tool sẽ tự giải nén
       từng cái, dịch, rồi đóng gói lại đúng vị trí cũ trước khi đóng gói
       container ngoài cùng.
    2) WORLD TEMPLATE (.mctemplate/.mcworld): addon không nằm ở gốc mà nằm
       trong behavior_packs/<tên addon>/ và resource_packs/<tên addon>/.
       Vì os.walk quét đệ quy mọi thư mục con nên các pack này vẫn được tìm
       thấy và dịch bình thường, không cần xử lý gì thêm ngoài việc cho phép
       đuôi file .mctemplate/.mcworld được nạp vào tool ngay từ đầu.
    """
    global CURRENT_NAME_LOC_KEYS, CURRENT_DESC_LOC_KEYS

    # ---- Bước 1: tìm và xử lý đệ quy các addon LỒNG bên trong (modpack) ----
    nested_archives = []
    for root, dirs, files in os.walk(folder_dir):
        for file in files:
            if file.lower().endswith(NESTED_ADDON_EXTENSIONS):
                nested_archives.append(os.path.join(root, file))

    for archive_path in nested_archives:
        print(f"   >> Phát hiện addon lồng bên trong: {os.path.basename(archive_path)}")
        nested_temp = archive_path + "__giai_nen_tam"
        try:
            os.makedirs(nested_temp, exist_ok=True)
            safe_extract_zip(archive_path, nested_temp)

            translate_pack_folder(nested_temp)  # đệ quy dịch addon con

            with zipfile.ZipFile(archive_path, 'w', zipfile.ZIP_DEFLATED) as zf:
                for r, d, fs in os.walk(nested_temp):
                    for f in fs:
                        fp = os.path.join(r, f)
                        arcname = os.path.relpath(fp, nested_temp)
                        zf.write(fp, arcname)
            print(f"   >> Đã dịch xong addon lồng: {os.path.basename(archive_path)}")
        except Exception as e:
            print(f"   [!] Lỗi xử lý addon lồng {os.path.basename(archive_path)}: {e}")
        finally:
            shutil.rmtree(nested_temp, ignore_errors=True)

    # ---- Bước 2: xử lý pack nằm trực tiếp (hoặc trong behavior_packs/ resource_packs/) ----
    prev_name_keys, prev_desc_keys = CURRENT_NAME_LOC_KEYS, CURRENT_DESC_LOC_KEYS
    CURRENT_NAME_LOC_KEYS, CURRENT_DESC_LOC_KEYS = scan_manifest_loc_keys(folder_dir)
    if CURRENT_NAME_LOC_KEYS or CURRENT_DESC_LOC_KEYS:
        print(f"   >> Phát hiện manifest dùng loc key: name={CURRENT_NAME_LOC_KEYS or '-'} | desc={CURRENT_DESC_LOC_KEYS or '-'}")

    files_to_process = []
    for root, dirs, files in os.walk(folder_dir):
        for file in files:
            if file.lower().endswith(NESTED_ADDON_EXTENSIONS):
                continue  # đã xử lý ở bước 1

            file_path = os.path.join(root, file)
            path_lower = file_path.lower().replace("\\", "/")

            if file.endswith(('.mcfunction', '.lang', '.js', '.ts')):
                files_to_process.append(file_path)
            elif file.endswith('.json'):
                if not any(b_dir in path_lower for b_dir in BLACKLIST_DIRS):
                    files_to_process.append(file_path)

    if files_to_process:
        print(f"   >> Tìm thấy {len(files_to_process)} file trong '{os.path.basename(folder_dir)}'. Đang dịch...")
        with ThreadPoolExecutor(max_workers=5) as executor:
            list(executor.map(process_single_file, files_to_process))

    ensure_vi_locale(folder_dir)

    CURRENT_NAME_LOC_KEYS, CURRENT_DESC_LOC_KEYS = prev_name_keys, prev_desc_keys


def process_addon(input_file):
    file_name = os.path.basename(input_file)
    print(f"\n==================================================")
    print(f">> Khởi chạy Tool Dịch (Hỗ Trợ Modpack & World Template): {file_name}")

    temp_dir = f"temp_{int(time.time())}_{os.getpid()}"
    output_file = os.path.join(os.path.dirname(input_file), f"[VietHoa]_{file_name}")

    os.makedirs(temp_dir, exist_ok=True)
    try:
        safe_extract_zip(input_file, temp_dir)
    except Exception as e:
        print(f"Lỗi giải nén {file_name}: {e}")
        shutil.rmtree(temp_dir, ignore_errors=True)
        return

    translate_pack_folder(temp_dir)

    print(f">> Đang đóng gói lại...")
    with zipfile.ZipFile(output_file, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk(temp_dir):
            for file in files:
                file_p = os.path.join(root, file)
                arcname = os.path.relpath(file_p, temp_dir)
                zipf.write(file_p, arcname)

    shutil.rmtree(temp_dir, ignore_errors=True)
    print(f" SUCCESS: Đã xuất file thành công -> [VietHoa]_{file_name}")


if __name__ == "__main__":
    targets = sys.argv[1:]
    if not targets:
        print(f"\n[?] Ngài ma vương hãy KÉO - THẢ file .mcaddon/.mcpack/.mcworld/.mctemplate trực tiếp vào file .bat để chạy nhé!")
        time.sleep(3)
    else:
        for target_file in targets:
            if os.path.exists(target_file) and target_file.lower().endswith(ACCEPTED_INPUT_EXTENSIONS):
                process_addon(target_file)
            else:
                print(f"[!] Bỏ qua (không đúng định dạng hỗ trợ): {target_file}")
        print("\n==================================================")
        print("HOÀN TẤT!")
