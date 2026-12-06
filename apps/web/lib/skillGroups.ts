// 6 Dec: which of the CV's own skill groups a newly added skill belongs in. A CV that lays its skills
// out as "Languages: …", "Data: …" keeps those groups (`Skill.group`), and a skill added from
// Upskills or the editor used to land at the end with none. The CV's groups are the person's own
// words, so they can't be matched by name; a skill is placed beside the skills it is the same kind
// as, by a small table of kinds. A kind is never shown: only the group an existing skill already has.
import type { Skill } from "./types";

type Kind = "language" | "framework" | "data" | "cloud" | "ai" | "office" | "design";

const KINDS: Record<Kind, string[]> = {
  language: [
    "python", "java", "javascript", "typescript", "c", "c++", "c#", "go", "golang", "rust", "ruby", "php", "kotlin",
    "swift", "scala", "r", "sql", "bash", "shell", "powershell", "matlab", "perl", "haskell", "elixir", "dart",
    "objective-c", "lua", "julia", "solidity", "html", "css", "sass",
  ],
  framework: [
    "react", "next.js", "nextjs", "angular", "vue", "vue.js", "svelte", "django", "flask", "fastapi", "spring",
    "spring boot", ".net", "asp.net", "node.js", "nodejs", "express", "nestjs", "rails", "ruby on rails", "laravel",
    "tailwind", "tailwind css", "redux", "jquery", "flutter", "react native", "graphql", "grpc", "pytest", "jest",
    "playwright", "selenium", "cypress", "junit", "unit testing",
  ],
  data: [
    "postgresql", "postgres", "mysql", "sqlite", "mongodb", "redis", "elasticsearch", "snowflake", "bigquery", "kafka",
    "spark", "pyspark", "airflow", "dbt", "dynamodb", "cassandra", "oracle", "sql server", "supabase", "pandas",
    "numpy", "databricks", "hadoop", "neo4j", "pgvector", "etl", "data modelling", "data modeling",
  ],
  cloud: [
    "docker", "kubernetes", "aws", "azure", "gcp", "google cloud", "terraform", "ansible", "jenkins",
    "github actions", "gitlab ci", "ci/cd", "git", "github", "gitlab", "bitbucket", "linux", "nginx", "helm",
    "prometheus", "grafana", "vercel", "heroku", "cloudflare", "serverless", "lambda", "postman", "jira", "devops",
  ],
  ai: [
    "langchain", "langgraph", "llamaindex", "pytorch", "tensorflow", "keras", "scikit-learn", "sklearn",
    "hugging face", "huggingface", "openai", "openai api", "claude", "claude code", "codex", "anthropic api", "llms",
    "llm", "rag", "whisper", "ollama", "pydantic", "machine learning", "deep learning", "nlp", "computer vision",
    "prompt engineering", "generative ai", "ai agents", "agents", "vector databases", "mlops", "xgboost",
  ],
  office: [
    "excel", "microsoft excel", "powerpoint", "word", "microsoft word", "microsoft office", "outlook", "vba",
    "power bi", "tableau", "looker", "sap", "quickbooks", "xero", "sage", "bloomberg", "bloomberg terminal",
    "salesforce", "hubspot", "google sheets", "notion", "sharepoint",
  ],
  design: ["figma", "sketch", "adobe xd", "photoshop", "illustrator", "indesign", "canva", "after effects", "premiere pro"],
};

const BY_NAME = new Map<string, Kind>(Object.entries(KINDS).flatMap(([kind, names]) => names.map((n) => [n, kind as Kind] as const)));

/** The kind of skill a name is, by the table or its shape ("…SQL" and "…DB" are databases, "AWS …"
 *  is cloud, "… AI" and "…LLM…" are AI), or null when it is none WERA can tell. */
export function skillKind(name: string): Kind | null {
  const key = name.trim().toLowerCase();
  if (!key) return null;
  const known = BY_NAME.get(key);
  if (known) return known;
  if (/(sql|db)$/.test(key)) return "data";
  if (/^(aws|azure|gcp|google cloud)\b/.test(key)) return "cloud";
  if (/\b(ai|llms?|gpt|genai)\b/.test(key)) return "ai";
  if (/^microsoft\b/.test(key)) return "office";
  return null;
}

/** What groups go under when the CV gives none, as the editor shows them. */
export const OTHER_SKILLS = "Other skills";

/** The group a new skill joins on this CV: the group most of its own kind already sit in, else
 *  "Other skills". Undefined when the CV groups none of its skills, so a CV laid out as one list
 *  stays one list. */
export function groupFor(name: string, skills: Pick<Skill, "name" | "aliases" | "group">[]): string | undefined {
  const grouped = skills.filter((s) => s.group?.trim());
  if (!grouped.length) return undefined;
  const kind = skillKind(name);
  if (kind) {
    const votes = new Map<string, number>();
    for (const s of grouped) {
      if ([s.name, ...(s.aliases ?? [])].some((n) => skillKind(n) === kind)) votes.set(s.group!.trim(), (votes.get(s.group!.trim()) ?? 0) + 1);
    }
    const best = [...votes].sort((a, b) => b[1] - a[1])[0];
    if (best) return best[0];
  }
  return OTHER_SKILLS;
}
