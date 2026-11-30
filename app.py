import streamlit as st
from pdf_slicer import extract_text_from_pdf
from ai_engine import extract_concepts

st.set_page_config(
    page_title="Zatona",
    page_icon="📚",
    layout="wide"
)

st.title("📚 Zatona")
st.subheader("Your Adaptive Learning Assistant")

st.divider()

st.header("Welcome to Zatona!")
st.write("Upload your lecture PDF and let Zatona help you study smarter.")

st.subheader("📄 Upload Your Lecture")

uploaded_file = st.file_uploader(
    "Choose your PDF file",
    type=["pdf"]
)

if uploaded_file:
    st.success(f"File uploaded: {uploaded_file.name}")

    if st.button("Analyze Lecture"):
        with st.spinner("Reading your lecture..."):
            try:
                uploaded_file.seek(0)

                pages = extract_text_from_pdf(uploaded_file)

                st.success("PDF read successfully!")

                for page in pages:
                    with st.expander(f"Page {page['page']}"):
                        st.write(page["text"])

                concepts = extract_concepts(pages)

                st.subheader("📚 Extracted Concepts")

                if concepts:
                    for item in concepts:
                        st.write(
                            f"Page {item['page']}: {item['concept']}"
                        )
                else:
                    st.warning("No concepts found.")

                if not any(page["text"].strip() for page in pages):
                    st.warning("No text found in this PDF.")

            except Exception as e:
                st.error(f"Error reading PDF: {e}")