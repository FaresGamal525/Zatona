from datetime import datetime
from pathlib import Path
import ctypes.util
import shutil
import subprocess
import sys
import tempfile
from jinja2 import Environment, FileSystemLoader


BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"


def _find_browser_executable() -> str | None:
    """Locate Edge or Chrome on the system for headless HTML-to-PDF fallback."""
    candidates = [
        shutil.which("msedge"),
        shutil.which("chrome"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return str(candidate)
    return None


def _compile_with_browser(html_content: str, output_path: Path) -> None:
    """Render HTML to PDF using headless Edge/Chrome when WeasyPrint GTK3 is unavailable."""
    browser = _find_browser_executable()
    if not browser:
        raise OSError(
            "WeasyPrint GTK3 libraries are missing and no Edge/Chrome executable was found."
        )

    base_href = TEMPLATES_DIR.resolve().as_uri().rstrip("/") + "/"
    if "<head>" in html_content:
        html_with_base = html_content.replace("<head>", f'<head>\n  <base href="{base_href}" />', 1)
    else:
        html_with_base = f'<base href="{base_href}" />\n{html_content}'

    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        suffix=".html",
        delete=False,
    ) as tmp_html:
        tmp_html.write(html_with_base)
        tmp_html_path = Path(tmp_html.name)

    try:
        subprocess.run(
            [
                browser,
                "--headless",
                "--disable-gpu",
                "--allow-file-access-from-files",
                "--no-pdf-header-footer",
                f"--print-to-pdf={output_path.resolve()}",
                tmp_html_path.resolve().as_uri(),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
        )
    finally:
        tmp_html_path.unlink(missing_ok=True)


def compile_study_guide_pdf(data: dict, output_pdf_path: str | Path) -> Path:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), autoescape=True)
    template = env.get_template("study_guide.html")

    normalized_sections = []
    for sec in data.get("sections", []):
        sec_copy = dict(sec)
        sec_copy["items"] = (
            sec_copy.get("items")
            or sec_copy.get("cards")
            or sec_copy.get("entries")
            or []
        )
        normalized_sections.append(sec_copy)

    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        **data,
        "sections": normalized_sections,
    }

    html_content = template.render(**payload)
    output_path = Path(output_pdf_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    use_weasyprint = True
    if sys.platform == "win32" and not ctypes.util.find_library("gobject-2.0-0"):
        use_weasyprint = False

    if use_weasyprint:
        try:
            from weasyprint import HTML

            HTML(string=html_content, base_url=str(TEMPLATES_DIR)).write_pdf(str(output_path))
            return output_path
        except (ImportError, OSError):
            pass

    _compile_with_browser(html_content, output_path)
    return output_path


if __name__ == "__main__":
    sample_data = {
        "title": "ملخص تجريبي - مشروع زيتونة",
        "subtitle": "اختبار تحويل القالب العربي RTL إلى PDF باستخدام WeasyPrint وخط Cairo",
        "course_name": "نظم المعلومات / المشروع",
        "sections": [
            {
                "title": "القسم الأول: مقدمة سريعة",
                "items": [
                    {
                        "heading": "التحقق من الخط والاتجاه",
                        "page_number": 1,
                        "summary": "هذا نص تجريبي باللغة العربية للتأكد من ظهور خط Cairo بشكل سليم ومحاذاة RTL بدون أي تقطيع في الحروف.",
                        "bullets": [
                            "دعم العناوين والنقاط التوضيحية",
                            "ترقيم الصفحات تلقائياً في أسفل الصفحة",
                        ],
                        "margin_note": "لو ظهر الخط والنص مظبوطين يبقى القالب والـ Compiler شغالين تمام.",
                    }
                ],
            }
        ],
    }

    out_file = compile_study_guide_pdf(sample_data, BASE_DIR / "test_study_guide.pdf")
    print(f"تم إنشاء ملف الـ PDF بنجاح: {out_file}")