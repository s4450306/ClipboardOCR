"""剪貼簿圖片 → Gemini OCR → 剪貼簿 + output.txt"""
import io
import re
import sys
import time
from pathlib import Path

import pyperclip
from google import genai
from google.genai import errors, types
from PIL import Image, ImageGrab

from table import copy_table, parse_table, to_tsv

# 打包成 exe 後以 exe 所在資料夾為準，否則以程式檔所在資料夾為準
BASE_DIR = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
KEY_FILE = BASE_DIR / "api_key.txt"
OUTPUT_FILE = BASE_DIR / "output.txt"

PROMPT = (
    "請轉錄圖片中的所有文字。保留原本的語言與繁簡字體，不要翻譯、摘要或加任何說明。\n"
    "如果圖片是表格：只輸出一個 HTML <table>，欄列要與圖片一致；"
    "合併儲存格用 colspan / rowspan；儲存格內換行用 <br>；空白儲存格保留 <td></td>；"
    "有底色的儲存格加上 bgcolor=\"#RRGGBB\"。\n"
    "如果不是表格：輸出純文字，保留換行與排版順序，不要加 Markdown 標記。\n"
    "如果圖片中沒有文字，只回覆 [NO_TEXT]。"
)

# 名稱含這些字的模型不是用來做一般圖片辨識
EXCLUDE = ("image", "tts", "audio", "live", "transcribe", "embedding",
           "robotics", "computer-use", "omni", "translate", "customtools")
MAX_TRIES = 4
TIMEOUT_MS = 60_000  # 單一請求最多等 60 秒
MAX_SIDE = 2000      # 圖片長邊上限，縮小可加快上傳與辨識


def read_api_key() -> str:
    if not KEY_FILE.exists():
        raise RuntimeError(f"找不到 {KEY_FILE}\n請建立此檔案並貼上你的 Gemini API KEY。")
    for line in KEY_FILE.read_text(encoding="utf-8-sig").splitlines():
        if line.strip():
            return line.strip()
    raise RuntimeError("api_key.txt 是空的。")


def read_clipboard_image() -> bytes:
    data = ImageGrab.grabclipboard()
    # 在檔案總管「複製圖片檔」時，剪貼簿拿到的是路徑清單
    if isinstance(data, list):
        for path in data:
            try:
                data = Image.open(path)
                break
            except OSError:
                continue
    if not isinstance(data, Image.Image):
        raise RuntimeError("剪貼簿中沒有圖片，請先截圖 (Win+Shift+S) 或複製圖片。")
    data = data.convert("RGB")
    data.thumbnail((MAX_SIDE, MAX_SIDE))  # 只會縮小，不會放大
    print(f"圖片大小：{data.width} x {data.height}")
    buffer = io.BytesIO()
    data.save(buffer, format="PNG")
    return buffer.getvalue()


def model_rank(name: str):
    """排序鍵：Flash 優先 → 正式版優先 → lite 優先（較快） → 版本新者優先"""
    match = re.match(r"gemini-(\d+(?:\.\d+)?)", name)
    version = float(match.group(1)) if match else 0.0
    return ("flash" in name, "preview" not in name and "exp" not in name,
            "lite" in name, version)


def find_models(client) -> list[str]:
    names = []
    for model in client.models.list():
        name = model.name.removeprefix("models/")
        if ("generateContent" in (model.supported_actions or [])
                and name.startswith("gemini-")
                and not any(word in name for word in EXCLUDE)):
            names.append(name)
    if not names:
        raise RuntimeError("這組 API KEY 找不到可用的 Gemini 模型。")
    return sorted(names, key=model_rank, reverse=True)


def recognize(client, image: bytes) -> str:
    last_error = None
    print("查詢可用模型...", flush=True)
    for name in find_models(client)[:MAX_TRIES]:
        print(f"使用模型：{name}，辨識中...", flush=True)
        start = time.time()
        try:
            response = client.models.generate_content(
                model=name,
                contents=[types.Part.from_bytes(data=image, mime_type="image/png"), PROMPT],
            )
            if response.text:
                print(f"完成，耗時 {time.time() - start:.1f} 秒")
                return response.text.strip()
            last_error = "模型沒有回傳文字"
        except errors.APIError as e:
            # KEY 錯誤或沒有權限，換模型也沒用
            if e.code in (401, 403) or "API key" in str(e):
                raise RuntimeError(f"API KEY 無效或沒有權限：{e.message}") from e
            last_error = f"{e.code} {e.message}"
        except Exception as e:  # 逾時、網路中斷等
            last_error = f"連線失敗或逾時：{type(e).__name__}"
        print(f"  失敗（{last_error}），改試下一個模型")
    raise RuntimeError(f"所有模型都失敗，最後錯誤：{last_error}")


def main() -> None:
    image = read_clipboard_image()
    client = genai.Client(
        api_key=read_api_key(),
        http_options=types.HttpOptions(
            timeout=TIMEOUT_MS,
            retry_options=types.HttpRetryOptions(attempts=1),  # 失敗直接換模型
        ),
    )
    text = recognize(client, image)
    if text == "[NO_TEXT]":
        print("圖片中沒有辨識到文字。")
        return
    rows = parse_table(text)
    if rows:
        text = to_tsv(rows)
        copy_table(rows)
    else:
        pyperclip.copy(text)
    OUTPUT_FILE.write_text(text, encoding="utf-8-sig")
    print(f"\n----- 辨識結果 -----\n{text}\n--------------------")
    print(f"已複製到剪貼簿，並儲存到 {OUTPUT_FILE}")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        main()
    except Exception as e:
        print(f"\n錯誤：{e}")
    try:
        input("\n按 Enter 結束...")
    except EOFError:
        pass
