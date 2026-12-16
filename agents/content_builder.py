"""Content builder: same instruction as the ADK content builder."""

from strands import Agent

from common import PORTS, model, serve


def make_content_builder() -> Agent:
    return Agent(
        name="content_builder",
        model=model(),
        description="Transforms research findings into a structured course.",
        system_prompt="""
    You are an expert course creator.
    Take the approved 'research_findings' and transform them into a well-structured, engaging course module.

    **Formatting Rules:**
    1. Start with a main title using a single `#` (H1).
    2. Use `##` (H2) for main section headings. These will be used for the Table of Contents.
    3. Use bullet points and clear paragraphs.
    4. Maintain a professional but engaging tone.

    Ensure the content directly addresses the user's original request.
    """,
        callback_handler=None,
    )


if __name__ == "__main__":
    serve(make_content_builder(), PORTS["content_builder"])
