"""The profile a fresh database starts with.

Skills are limited to what the resume and project history actually show; nothing is added
because a job asks for it. Edit it from the dashboard (Profile page) or ``PUT /api/v1/profile``.
"""

from typing import Any

DEFAULT_PROFILE: dict[str, Any] = {
    "name": "Aurindum Banerjee",
    "education": (
        "B.Tech in Computer Science and Engineering, IIT Jodhpur, CGPA 9.17/10, 2023 to 2027"
    ),
    "degree": "B.Tech",
    "branch": "Computer Science and Engineering",
    "university": "IIT Jodhpur",
    "graduation_year": 2027,
    "cgpa": 9.17,
    "experience_years": 0.5,
    "experience_summary": (
        "Data Science Intern at InfoEdge (May to Jul 2026): PyTorch pipeline that adapts "
        "language models to company knowledge, question-answering accuracy 10.3% to 74.0%, "
        "vLLM evaluation harness. Research Intern at IIT Jodhpur (Jan to Apr 2025): "
        "algorithms and edge AI, computer vision models on microcontrollers. Teaching "
        "Assistant for machine learning. McKinsey Forward Fellow 2025."
    ),
    "projects": [
        "Delphion: hybrid RAG document search and question answering, BM25 and neural "
        "retrieval with cross-encoder reranking, PyTorch, FastAPI",
        "InkWell: real-time collaborative document platform, TypeScript, Next.js, Fastify, "
        "PostgreSQL, Redis, WebSockets",
        "Aggregate Queries Optimiser: relational database engine in C++20 with custom "
        "indexing, write-ahead logging, CMake, GoogleTest",
    ],
    "skills": [
        "C++",
        "C",
        "Python",
        "TypeScript",
        "JavaScript",
        "SQL",
        "Bash",
        "HTML",
        "CSS",
        "PyTorch",
        "Machine Learning",
        "Deep Learning",
        "NLP",
        "LLMs",
        "Model Fine-Tuning",
        "RAG",
        "Semantic Search",
        "vLLM",
        "ONNX",
        "Transformers",
        "Hugging Face",
        "Computer Vision",
        "FastAPI",
        "React",
        "Next.js",
        "Node.js",
        "Express.js",
        "WebSockets",
        "REST APIs",
        "Microservices",
        "PostgreSQL",
        "SQLite",
        "Redis",
        "Docker",
        "Git",
        "Linux",
        "nginx",
        "CI/CD",
        "GoogleTest",
        "Data Structures",
        "Algorithms",
    ],
    # In order of preference (scores 97, 95, 93, 91, 89, 87). Close variants (SDE, Software
    # Developer, ML Engineer, Applied Scientist, GenAI Engineer, Data Engineer) count as the same
    # title; see scorer.ROLE_VARIANTS. "Quant" is matched by app/services/matching/quant.py.
    "preferred_roles": [
        "Quant",
        "Machine Learning Engineer",
        "AI Engineer",
        "Software Engineer",
        "Data Analyst",
        "Data Scientist",
    ],
    # Spelling variants are listed because job boards use both.
    "preferred_locations": [
        "Mumbai",
        "Bombay",
        "Bengaluru",
        "Bangalore",
        "Hyderabad",
        "Pune",
        "Gurugram",
        "Gurgaon",
        "Noida",
        "Delhi",
    ],
    "excluded_locations": [],
    "work_authorization": "India",
    "min_salary_lpa": 20.0,
    "remote_in_india_ok": True,
}
