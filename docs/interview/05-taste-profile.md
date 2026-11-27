# 05 · Taste profile and feedback learning

### Q: How does the app personalise rankings?
Every job has an embedding, a 384-number "meaning fingerprint". Similar jobs sit close together on this map. My 👍 jobs form a **likes** region and my 👎 jobs a **dislikes** region. A new job's taste score is its closeness to my likes minus half its closeness to my dislikes (× 100, clamped to 0–100), plus small capped boosts for companies and work modes I liked.

### Q: What if I like two very different kinds of jobs?
One average would land in between and match neither. So liked jobs are clustered into **up to 3 interest centroids** with a small weighted k-means (1 cluster under 6 likes, 2 under 15, then 3), and a job is scored against its closest cluster.

### Q: Doesn't one 👎 punish a whole category unfairly?
Dislikes carry a reason. "Too senior" lowers the taste score of Stretch jobs, "don't like this company" penalises only that company, "location" only that city, and only "not interested in this field" feeds the dislikes centroid. "Other" is just recorded. After each rating the ranked jobs are re-scored straight away (no models needed: job embeddings are already stored).

### Q: Cold start: what happens before I rate anything?
The likes centroid starts as my resume's embedding. As ratings come in, they gradually take over (roughly after 20+ ratings). Recent ratings are weighted more (time decay with a 30-day half-life), so the profile follows changing interests.

### Q: How do you avoid a filter bubble?
Exploration picks always include some jobs outside my usual area. If I 👍 three or more AI picks in the same role, the app suggests adding that role to my targets (`GET /api/feed/suggested-roles`).

### Q: Where is actual machine learning?
Once there are **50 ratings** (configurable), a **logistic regression** predicts the chance I'll 👍 a job from ten signals: AI score, rerank score, the three retrieval parts (keyword, meaning, skills), taste score, freshness, company boost, and remote and stretch flags. The signals are saved on the feedback row at the moment I rate, before that rating moves my taste profile, so the model never sees its own answer. It's validated on my newest ratings (a time split) and only replaces my hand-set weights if it ranks them better. Details, the guard and the numbers are in [13 · Evaluation and learning](13-evaluation-and-learning.md).

### Q: Does it work on real data yet?
Not measured yet: the learner needs 50 real ratings and the deployed app has none so far. On synthetic ratings where one signal drives the likes, that signal's coefficient dominates (taste weight > 0.6, validation AUC ≈ 0.9 vs ≈ 0.6 for the hand weights). I'll put the real AUCs here once I've rated enough jobs.

### Q: One-line version?
"Embedding-based taste vectors with multi-centroid clustering and time decay, reason-aware negative feedback, resume-seeded cold start, exploration against filter bubbles, and a logistic regression that learns the ranking weights from my own ratings, used only when it beats my hand-set weights on newer ratings."
