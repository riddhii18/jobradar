import { describe, expect, it } from "vitest";
import { loadTopics, parseTopic, searchTopics } from "./interview";

const MD = `# 04 · Matching

Intro text.

### Q: How do you rank jobs?
A funnel: **filters**, retrieval, rerank.

| a | b |
|---|---|
| 1 | 2 |

### Q: What about cost?
Only ~50 jobs reach the LLM.
`;

describe("interview content", () => {
  it("splits a file into title, intro and questions", () => {
    const t = parseTopic("04-matching", MD);
    expect(t.title).toBe("04 · Matching");
    expect(t.intro).toBe("Intro text.");
    expect(t.questions.map((q) => q.question)).toEqual(["How do you rank jobs?", "What about cost?"]);
    expect(t.questions[0].answer).toContain("| 1 | 2 |");
  });

  it("search keeps only matching questions", () => {
    const topics = [parseTopic("04", MD)];
    expect(searchTopics(topics, "LLM")[0].questions).toHaveLength(1);
    expect(searchTopics(topics, "nothing-like-this")).toEqual([]);
    expect(searchTopics(topics, "")).toBe(topics);
  });

  it("bundles the docs/interview files", () => {
    const topics = loadTopics();
    expect(topics.length).toBeGreaterThanOrEqual(10);
    expect(topics.some((t) => t.slug === "04-matching" && t.questions.length > 0)).toBe(true);
  });
});
