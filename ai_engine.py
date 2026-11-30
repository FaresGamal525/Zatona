def extract_concepts(pages):
    """
    Temporary concept extraction for testing.
    This is not AI analysis yet.
    """

    concepts = []

    for page in pages:
        text = page["text"].strip()

        if not text:
            continue

        paragraphs = [
            paragraph.strip()
            for paragraph in text.split("\n")
            if paragraph.strip()
        ]

        for paragraph in paragraphs:
            if len(paragraph) > 30:
                concepts.append({
                    "page": page["page"],
                    "concept": paragraph
                })

    return concepts