from datetime import datetime
from pathlib import Path
from jinja2 import Environment, FileSystemLoader
from weasyprint import HTML

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"


# spacing / layout check
def compile_study_guide(
    student_name: str,
    doc_title: str,
    revision_sections: list[dict],
    output_pdf_path: str | Path,
    retest_base_url: str | None = None,
) -> str:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), autoescape=True)
    template = env.get_template("study_guide.html")

    normalized_sections = []
    for sec in revision_sections or []:
        sec_copy = dict(sec)
        sec_copy["crops"] = sec_copy.get("crops") or []

        raw_notes = sec_copy.get("margin_notes")
        if raw_notes is None:
            sec_copy["margin_notes"] = []
        elif isinstance(raw_notes, list):
            sec_copy["margin_notes"] = raw_notes
        else:
            sec_copy["margin_notes"] = [str(raw_notes)]

        if "items" not in sec_copy:
            sec_copy["items"] = sec_copy.get("cards") or sec_copy.get("entries") or []

        normalized_sections.append(sec_copy)

    payload = {
        "student_name": student_name,
        "doc_title": doc_title,
        "title": doc_title,
        "subtitle": f"إعداد الطالب: {student_name}",
        "course_name": doc_title,
        "retest_base_url": retest_base_url,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "sections": normalized_sections,
        "revision_sections": normalized_sections,
    }

    html_content = template.render(**payload)
    out_path = Path(output_pdf_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    HTML(string=html_content, base_url=str(TEMPLATES_DIR)).write_pdf(str(out_path))
    return str(out_path)


def compile_study_guide_pdf(data: dict, output_pdf_path: str | Path) -> Path:
    student_name = data.get("student_name") or "طالب"
    doc_title = data.get("doc_title") or data.get("title") or "دليل المراجعة"
    sections = data.get("revision_sections") or data.get("sections") or []
    result_path = compile_study_guide(
        student_name=student_name,
        doc_title=doc_title,
        revision_sections=sections,
        output_pdf_path=output_pdf_path,
    )
    return Path(result_path)


if __name__ == "__main__":
    sample_data = {
        "student_name": "السيد سمير",
        "doc_title": "مشروع زيتونة - ملخص تجريبي",
        "sections": [
            {
                "concept_id": "C1",
                "concept_name": "القسم الأول: مقدمة سريعة",
                "status": "weak",
                "mastery_score": 45,
                "crops": [],
                "margin_notes": ["راجع النقطة دي من الكتاب والتسجيل."],
                "items": [
                    {
                        "heading": "التأكد من الخط والاتجاه",
                        "page_number": 1,
                        "summary": "اختبار سريع للغة العربية مع WeasyPrint وخط Cairo.",
                        "bullets": [
                            "دعم الاتجاه من اليمين لليسار RTL",
                            "ظهور خط Cairo بشكل سليم",
                            "ترقيم الصفحات تلقائياً في أسفل الصفحة",
                        ],
                    }
                ],
            }
        ],
    }

    out_file = compile_study_guide_pdf(sample_data, BASE_DIR / "test_study_guide.pdf")
    print(f"تم إنشاء ملف الـ PDF بنجاح: {out_file}")