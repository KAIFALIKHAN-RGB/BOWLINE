MAX_CONTEXT_CHARACTERS = 24_000


def build_context(
    retrieved_chunks,
    max_characters=MAX_CONTEXT_CHARACTERS,
    include_repository=False,
):
    """
    Convert retrieved code chunks into a structured context for the LLM.
    """

    if not retrieved_chunks:
        return ""
    if (
        not isinstance(max_characters, int)
        or isinstance(max_characters, bool)
        or max_characters <= 0
    ):
        raise ValueError("max_characters must be a positive integer.")

    context_parts = []

    source_number = 1
    for chunk in retrieved_chunks:
        if not isinstance(chunk, dict):
            continue

        metadata = chunk.get("metadata")

        if not isinstance(metadata, dict):
            metadata = {}
            
        code = chunk.get("code", "")

        if not isinstance(code, str) or not code.strip():
            continue

        file_path = metadata.get("file_path", "Unknown")
        repository = metadata.get("repository")
        name = metadata.get("name", "Unknown")
        start_line = metadata.get("start_line", "?")
        end_line = metadata.get("end_line", "?")

        origin = chunk.get("source_origin", "vector")
        origin_label = "Graph Context" if origin == "graph" else "Vector Source"
        context_prefix = (
            f"[{origin_label} {source_number}]\n"
            + (f"Repository: {repository}\n" if include_repository and repository else "")
            + f"File: {file_path}\n"
            + f"Symbol: {name}\n"
            + f"Lines: {start_line} - {end_line}\n"
            + f"Code:\n"
            + f"```python\n"
        )
        context_suffix = "\n```"
        context = f"{context_prefix}{code.strip()}{context_suffix}"
        existing_length = sum(len(part) for part in context_parts)
        existing_length += 2 * max(0, len(context_parts) - 1)
        remaining = max_characters - existing_length - (2 if context_parts else 0)
        if remaining <= 0:
            break
        if len(context) > remaining:
            code_budget = remaining - len(context_prefix) - len(context_suffix)
            if code_budget <= 0:
                break
            context = (
                f"{context_prefix}{code.strip()[:code_budget].rstrip()}"
                f"{context_suffix}"
            )

        context_parts.append(context)
        source_number += 1

    return "\n\n".join(context_parts)
