// Interview tab content: docs/interview/*.md, bundled into the app at build time.

export interface QA {
  question: string;
  answer: string;
}

export interface Topic {
  slug: string;
  title: string;
  intro: string;
  questions: QA[];
}

/** Split one markdown file into its title, intro text and "### Q: ..." sections. */
export function parseTopic(slug: string, markdown: string): Topic {
  const lines = markdown.replace(/\r\n/g, "\n").split("\n");
  let title = slug;
  const intro: string[] = [];
  const questions: QA[] = [];
  let current: QA | null = null;
  for (const line of lines) {
    const h1 = /^# (.+)/.exec(line);
    const h3 = /^###\s+(?:Q:\s*)?(.+)/.exec(line);
    if (h1 && !current && title === slug) {
      title = h1[1].trim();
    } else if (h3) {
      current = { question: h3[1].trim(), answer: "" };
      questions.push(current);
    } else if (current) {
      current.answer += line + "\n";
    } else {
      intro.push(line);
    }
  }
  for (const q of questions) q.answer = q.answer.trim();
  return { slug, title, intro: intro.join("\n").trim(), questions };
}

/** Keep the topics and questions that contain every word of the search. */
export function searchTopics(topics: Topic[], search: string): Topic[] {
  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return topics;
  const hit = (text: string) => words.every((w) => text.toLowerCase().includes(w));
  const out: Topic[] = [];
  for (const t of topics) {
    const questions = t.questions.filter((q) => hit(`${q.question}\n${q.answer}`));
    if (questions.length > 0) out.push({ ...t, questions });
    else if (hit(`${t.title}\n${t.intro}`)) out.push(t);
  }
  return out;
}

const files = import.meta.glob("../../../docs/interview/*.md", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

export function loadTopics(): Topic[] {
  return Object.entries(files)
    .filter(([path]) => !path.endsWith("README.md"))
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([path, md]) => parseTopic(path.split("/").pop()!.replace(/\.md$/, ""), md));
}
