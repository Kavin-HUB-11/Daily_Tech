"""The fifteen technology categories and the rules used to recognise them.

Keyword lists are matched on word boundaries, case-insensitively. Each keyword
counts once per article. Keep lists specific: generic words such as "model" or
"platform" create false positives and are left out on purpose.
"""
from __future__ import annotations

CATEGORIES: tuple[str, ...] = (
    "Artificial Intelligence and Generative AI",
    "Software Development and Programming",
    "Cloud Computing",
    "DevOps and Infrastructure",
    "Cybersecurity",
    "Hardware and Semiconductors",
    "Consumer Technology and Gadgets",
    "Databases and Data Engineering",
    "Robotics and Automation",
    "Space and Emerging Technologies",
    "Big Tech Companies and Startups",
    "Internet and Networking",
    "FinTech and Blockchain",
    "Scientific Research and Innovation",
    "Technology Policy, Privacy and Regulation",
)

CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Artificial Intelligence and Generative AI": (
        "ai", "artificial intelligence", "generative ai", "llm", "llms", "large language model",
        "language model", "gpt", "chatgpt", "claude", "gemini", "openai", "anthropic", "mistral",
        "llama", "agent", "agents", "agentic", "rag", "mcp", "neural network", "transformer",
        "diffusion model", "chatbot", "copilot", "deepmind",
    ),
    "Software Development and Programming": (
        "python", "java", "javascript", "typescript", "rust", "golang", "spring boot", "react",
        "angular", "next.js", "framework", "ide", "developer tools", "developers", "open-source",
        "open source", "github", "compiler", "sdk", "programming", "npm", "vscode", "software engineering",
    ),
    "Cloud Computing": (
        "aws", "amazon web services", "azure", "google cloud", "cloud", "serverless", "saas",
        "hyperscaler", "cloud service", "cloud services",
    ),
    "DevOps and Infrastructure": (
        "docker", "kubernetes", "k8s", "ci/cd", "gitops", "linux", "terraform", "ansible",
        "observability", "monitoring", "devops", "infrastructure", "prometheus", "outage", "outages",
    ),
    "Cybersecurity": (
        "cve", "vulnerability", "vulnerabilities", "zero-day", "zero day", "breach", "breached",
        "cyberattack", "cyber attack", "ransomware", "malware", "hackers", "hacked", "exploit",
        "exploited", "phishing", "data leak", "security patch", "security flaw", "security advisory",
    ),
    "Hardware and Semiconductors": (
        "nvidia", "amd", "intel", "qualcomm", "gpu", "gpus", "cpu", "cpus", "chip", "chips",
        "semiconductor", "semiconductors", "tsmc", "foundry", "wafer", "processor", "blackwell",
    ),
    "Consumer Technology and Gadgets": (
        "smartphone", "smartphones", "iphone", "android", "ios", "windows", "laptop", "laptops",
        "wearable", "wearables", "smartwatch", "headphones", "gadget", "gadgets", "pixel", "galaxy",
        "tablet", "macbook",
    ),
    "Databases and Data Engineering": (
        "postgresql", "postgres", "mysql", "mongodb", "database", "databases", "vector database",
        "data engineering", "data pipeline", "data warehouse", "snowflake", "databricks", "sql",
    ),
    "Robotics and Automation": (
        "robot", "robots", "robotics", "humanoid", "rpa", "automation", "autonomous vehicle",
        "autonomous vehicles", "drone", "drones",
    ),
    "Space and Emerging Technologies": (
        "nasa", "isro", "spacex", "satellite", "satellites", "quantum", "quantum computing",
        "augmented reality", "virtual reality", "spatial computing", "space mission",
    ),
    "Big Tech Companies and Startups": (
        "google", "microsoft", "apple", "amazon", "startup", "startups", "funding round",
        "raises", "raised", "acquires", "acquisition", "acquisitions", "merger", "layoffs",
        "valuation", "ipo", "venture", "cfo", "ceo", "chief executive", "appoints", "appointed",
        "hires", "hired",
    ),
    "Internet and Networking": (
        "5g", "6g", "wi-fi", "wifi", "network", "networking", "dns", "broadband", "internet",
        "bgp", "router", "routers", "fiber", "networking protocol",
    ),
    "FinTech and Blockchain": (
        "upi", "payments", "payment", "fintech", "blockchain", "bitcoin", "ethereum", "crypto",
        "web3", "stablecoin", "digital payments", "neobank",
    ),
    "Scientific Research and Innovation": (
        "research", "paper", "papers", "study", "scientists", "breakthrough", "arxiv",
        "experiment", "university", "researchers",
    ),
    "Technology Policy, Privacy and Regulation": (
        "regulation", "regulator", "regulators", "regulatory", "privacy", "gdpr", "legislation",
        "policy", "antitrust", "compliance", "government", "parliament", "ministry", "eu ai act",
        "lawmakers", "lawsuit",
    ),
}

# Terms that are highly specific to one category. They count three times as much as a
# generic keyword, so "CVE in Kubernetes used by AWS" is a cybersecurity story, not cloud.
HIGH_SIGNAL_KEYWORDS: frozenset[str] = frozenset({
    "cve", "zero-day", "zero day", "ransomware", "malware", "phishing", "cyberattack", "cyber attack",
    "breach", "breached", "vulnerability", "vulnerabilities", "exploited", "semiconductor",
    "semiconductors", "tsmc", "blackwell", "upi", "stablecoin", "web3", "gdpr", "eu ai act", "isro",
    "spacex", "nasa", "llm", "llms", "large language model", "gpu", "gpus",
})
HIGH_SIGNAL_WEIGHT = 3


def keyword_weight(keyword: str) -> int:
    return HIGH_SIGNAL_WEIGHT if keyword in HIGH_SIGNAL_KEYWORDS else 1


# Known organisations, matched on word boundaries. Used for the "companies involved" field.
COMPANIES: tuple[str, ...] = (
    "OpenAI", "Anthropic", "Google", "Microsoft", "Apple", "Meta", "Amazon", "NVIDIA", "AMD",
    "Intel", "Qualcomm", "Samsung", "Tesla", "SpaceX", "ISRO", "NASA", "IBM", "Oracle",
    "Salesforce", "Mistral", "xAI", "DeepMind", "TSMC", "Infosys", "TCS", "Reliance", "Paytm",
    "Flipkart", "Zoho", "Hugging Face", "Nvidia",
)
