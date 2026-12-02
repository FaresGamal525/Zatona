from datetime import datetime
from pathlib import Path
from jinja2 import Environment, FileSystemLoader
from weasyprint import HTML


BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"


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

    HTML(string=html_content, base_url=str(TEMPLATES_DIR)).write_pdf(str(output_path))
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