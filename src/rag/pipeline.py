import time
from src.generation import llm_client

from src.retrieval.retriever import search
from src.generation.context_builder import build_context
from src.generation.llm_client import generate_answer, generate_repository_overview
from src.rag.repository_overview import (
    build_repository_overview,
    is_repository_overview_question,
)
from src.rag.code_intelligence_router import (
    build_code_intelligence_evidence,
    detect_code_intelligence_intents,
)
from src.relationships.import_graph import build_import_graph
from src.retrieval.graph_aware_retriever import graph_aware_search
from src.utils.repository_paths import get_repository_path
import src.retrieval.retriever as retriever_module


def run_rag_pipeline(
    question,
    repository=None,
    k=3,
    threshold=35.0,
    graph_aware=False,
):
    """
    Run the complete RAG pipeline:
    retrieval -> context building -> answer generation
    """

    if not question or not question.strip():
        raise ValueError("Question cannot be empty.")

    # Whole-repository overview questions use repository structure as evidence.
    if repository and is_repository_overview_question(question):
        overview_started_at = time.perf_counter()
        try:
            overview = build_repository_overview(repository)
        except Exception:
            overview = None
        if overview and overview.get("readme") and not overview["sources"]:
            # An overview explicitly asks for the project description. Fetch only
            # the indexed root README, keeping the real vector scores and lines.
            readme = overview["readme"]
            matches = search(query=question, repository=repository, k=1,
                             file_paths=[readme], start_line=1, threshold=0)["results"]
            for match in matches:
                meta = match["metadata"]
                if (meta.get("repository") != repository or meta.get("file_path") != readme
                        or meta.get("start_line") != 1):
                    continue
                intro = match["code"].split("\n---", 1)[0].split("\n## ", 1)[0].rstrip()
                if intro.strip():
                    overview["sources"] = [dict(match, code=intro, metadata={
                        **meta, "end_line": len(intro.splitlines()),
                    })]
                    overview["context"] = f"{readme}:\n{intro}"
                    overview["excerpt"] = intro
                break
        if overview and overview["sources"]:
            if overview.get("excerpt") and not llm_client.api_key:
                return {
                    "answer": "From the repository README:\n\n" + overview["excerpt"],
                    "sources": overview["sources"],
                    "retrieval_time_ms": round((time.perf_counter() - overview_started_at) * 1000, 2),
                    "retrieval_mode": "vector",
                    "retrieval_fallback": None,
                }
            answer = generate_repository_overview(
                question,
                overview["context"],
                repository,
            )
            return {
                "answer": answer,
                "sources": overview["sources"],
                "retrieval_time_ms": round(
                    (time.perf_counter() - overview_started_at) * 1000, 2
                ),
                "retrieval_mode": "vector",
                "retrieval_fallback": None,
            }

    # Broad startup, routing, and framework questions use targeted evidence
    # from repository source and the import graph. The vector threshold is
    # unchanged; vector search stays the fallback when no targeted evidence
    # exists.
    targeted_evidence = None
    if repository:
        targeted_intents = detect_code_intelligence_intents(question)
        if targeted_intents:
            try:
                targeted_evidence = build_code_intelligence_evidence(
                    question,
                    repository,
                    k=k,
                    intents=targeted_intents,
                )
            except Exception:
                targeted_evidence = None

    # Step 1: Retrieve relevant code chunks
    if graph_aware and repository:
        repository_path = get_repository_path(repository)
    else:
        repository_path = None

    retrieval_mode = "vector"
    retrieval_fallback = None

    if targeted_evidence and targeted_evidence.get("sources"):
        retrieval_output = {
            "results": targeted_evidence["sources"][:k],
            "retrieval_time_ms": targeted_evidence["retrieval_time_ms"],
        }
    elif graph_aware and repository_path:
        try:
            graph = build_import_graph(repository_path)

            retrieval_output = graph_aware_search(
                retriever=retriever_module,
                graph=graph,
                query=question,
                repository=repository,
                k=k,
                threshold=threshold,
            )
            retrieval_mode = "graph"
        except Exception:
            retrieval_output = search(
                query=question,
                repository=repository,
                k=k,
                threshold=threshold,
            )
            retrieval_fallback = "graph_retrieval_failed"
    elif graph_aware:
        retrieval_output = search(
            query=question,
            repository=repository,
            k=k,
            threshold=threshold,
        )
        retrieval_fallback = "repository_path_unavailable"
    else:
        retrieval_output = search(
            query=question,
            repository=repository,
            k=k,
            threshold=threshold,
        )

    retrieved_chunks = retrieval_output["results"]
    if retrieval_mode == "graph":
        retrieved_chunks = [
            (
                chunk
                if "source_origin" in chunk
                else {**chunk, "source_origin": "vector"}
            )
            for chunk in retrieved_chunks
        ]

    # Step 2: Stop if no relevant code was found
    if not retrieved_chunks:
        return {
            "answer": "No relevant code chunks found.",
            "sources": [],
            "retrieval_time_ms": retrieval_output["retrieval_time_ms"],
            "retrieval_mode": retrieval_mode,
            "retrieval_fallback": retrieval_fallback,
        }

    # Step 3: Build structured context for the LLM
    context = build_context(retrieved_chunks)

    # Step 4: Generate a grounded answer
    answer = generate_answer(question, context)

    # Step 5: Return structured pipeline output
    return {
        "answer": answer,
        "sources": retrieved_chunks,
        "retrieval_time_ms": retrieval_output["retrieval_time_ms"],
        "retrieval_mode": retrieval_mode,
        "retrieval_fallback": retrieval_fallback,
    }
