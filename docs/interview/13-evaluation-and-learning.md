# 13 · Evaluation and learned weights

### Q: How do you know a change to the matcher made it better?
With an offline eval (`scripts/eval_matching.py`, metric code in `app/evaluation.py`). A labels file says which jobs are relevant for my resume, one JSON line per job: `{"job_id": 123, "relevant": true}` or graded `{"job_id": 123, "grade": 2}` (0–3). The labelled jobs are ranked four ways, by the score each stage leaves behind: **retrieval only → + rerank → + LLM judge → final score**. For each I report **precision@10** (how many of the top 10 are relevant) and **nDCG@10** (like precision, but a relevant job at rank 1 counts more than one at rank 9, and grades count). Every eval is stored in `eval_runs` and the latest shows on the **Insights** page.

### Q: Where do the labels come from?
Two places. I can write or grade a file by hand. Or `python -m scripts.eval_matching export-feedback labels.jsonl` turns my own 👍/👎 into labels (👍 = relevant), and `run --from-feedback` uses them directly. The nightly task re-runs the feedback eval after retraining.

### Q: What's the catch with feedback labels?
Selection bias: I only rate jobs the feed showed me, so they are already the top of the final ranking. The eval can tell which stage orders *those* jobs best, but it can't see a great job retrieval missed. That's why a hand-labelled file (including jobs from further down) is still worth having for big changes.

### Q: Why precision@10 and nDCG, not accuracy?
The product is a ranked list on a phone; I look at the top 10. Accuracy over all jobs would be dominated by thousands of easy "no" jobs. Precision@10 is the plain-words number ("6 of my top 10 are good"); nDCG adds position and grades.

### Q: How do the learned weights work?
1. **Signals.** When I rate a job, ten signals are saved with the rating: AI score, rerank score, the retrieval parts (keyword, meaning, skills), taste score, freshness, company boost, remote and stretch flags. They're saved *before* the rating updates my taste profile, otherwise the taste score would already contain the answer (label leakage).
2. **Model.** Logistic regression on standardised signals (z-scores), predicting P(👍). Class-balanced sample weights, because I'll rate many more 👎 than 👍 (or the other way round), and a small L2 penalty.
3. **Validation.** A **time split**: the oldest 75% train, the newest 25% validate. A random split would let the model learn from ratings made after the ones it's tested on; my tastes drift, so that would flatter it.
4. **From coefficients to weights.** The final score stays a weighted average of four 0–100 parts (AI, retrieval/rerank, freshness, taste), so Strong/Possible keep their meaning. Each part's weight is its coefficient back on the raw scale (coef ÷ std), negatives clipped to 0, normalised to sum to 1. The other six signals don't get a weight; they explain.
5. **Guard.** On the validation ratings I compute the AUC of the final score with the learned weights and with my hand-set weights. The learned ones are used only if they're higher **and** "Use learned weights" is on in Settings. Rejected trainings are stored too, with the reason, in `ranking_models` (coefficients, means, stds, metrics, n, trained_at).

### Q: Why logistic regression and not a gradient-boosted model or a neural net?
A few hundred ratings and ten features: anything more flexible overfits. Logistic regression gives one coefficient per signal that I can read out ("a high AI score makes a 👍 more likely"), trains in milliseconds, and maps directly onto the weighted-average score I already have.

### Q: Why numpy instead of scikit-learn?
It's ~20 lines of gradient descent on a convex loss, so it reaches the same answer as a library solver, and I can explain every line. It also keeps scikit-learn (and SciPy) out of the API image for one small model. If the model grew (more features, cross-validation, calibration), I'd switch to scikit-learn.

### Q: What is AUC, in one sentence?
The chance that a random job I liked scores higher than a random job I didn't (0.5 = coin flip, 1.0 = perfect). It only cares about order, which is all a feed needs.

### Q: When does it retrain?
Celery Beat runs `learn_nightly` at 05:30 UTC. It retrains once there are 10 new ratings since the last model (the first time: 50 in total), re-scores the feed if the active weights changed, and refreshes the feedback eval. "Retrain now" (Settings or Insights) does the same on demand.

### Q: What does "what matters to you" show?
The biggest standardised coefficients in plain words, up to three each way, e.g. "▲ Similarity to jobs you liked before makes a 👍 more likely", "▼ A stretch role makes a 👍 less likely". Standardising makes them comparable: each is the change in log-odds for one standard deviation of that signal.

### Q: What did the tests show?
On synthetic ratings where only the taste score drives the likes, taste gets the largest coefficient and > 60% of the weight, and the learned weights beat the default hand weights on validation AUC. When the hand weights are already perfect (AI-only weights and AI-only likes, AUC 1.0), the guard rejects the learned ones and records why. Real numbers go here once I have 50 real ratings.

### Q: One-line version?
"An offline eval with precision@10 and nDCG per pipeline stage, plus a leakage-free, time-validated logistic regression on my own ratings that re-weights the final score only when it measurably ranks better than my hand-set weights."
