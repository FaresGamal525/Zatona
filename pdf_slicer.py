import fitz


def extract_text_from_pdf(pdf_file):
    """
    Extract text from all pages of a PDF file.
    """

    document = fitz.open(stream=pdf_file.read(), filetype="pdf")

    extracted_pages = []

    for page_number, page in enumerate(document, start=1):
        text = page.get_text()

        extracted_pages.append({
            "page": page_number,
            "text": text
        })

    document.close()

    return extracted_pages