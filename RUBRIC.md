# Rubric and methodological notes

## Rating anchors (apply to each of P1–P6)

1. **Very weak evidence** — little or no meaningful supporting evidence after successful extraction.
2. **Limited evidence** — some relevant evidence, with major details missing.
3. **Satisfactory evidence** — adequate evidence with identifiable gaps.
4. **Strong evidence** — clear, relevant and detailed evidence.
5. **Excellent evidence** — substantial, specific evidence showing depth, ownership, outcomes or impact.

These are ratings of evidence visible in the document, not verified ability. The current implementation uses transparent keyword/structure proxies and cannot reliably judge semantic context. Every rating therefore requires manual review. A missing excerpt is not evidence that a person lacks the capability.

## Parameter-specific interpretation

- **P1 Practical Experience and Applied Work:** Freshers are assessed through project/applied-work signals (implementation, method/tool detail, project evidence, outcomes); employment is not required. Experienced candidates additionally use work/project sections, chronology and action-oriented evidence. A project is not rewarded merely for listing technologies.
- **P2 Skills and Competencies:** Listed skill dictionary terms and skill application context are proxies. Listing a skill alone does not establish proficiency; keyword frequency is not the rating itself.
- **P3 Education, Credentials and Continuous Learning:** Education/credential/course evidence and broad degree-family text detection only. Institution classification is separate and currently contributes no points. No institution tiers are configured because no source has been validated.
- **P4 Achievements and Demonstrated Impact:** Action-oriented statements and metric-like sentences are detected. Numbers are not automatically achievements; attribution and context need human review.
- **P5 Leadership, Collaboration and Initiative:** Explicit leadership/team/coordination terms are detected; personality is not inferred from demographics or identity.
- **P6 CV Quality and Parseability:** Extracted text length, detected headings, bullets and line structure are used. This is not a complete visual-layout or grammar audit. Extraction failure is rejected rather than treated as low competence.

## Provisional AHP matrices

Matrices in `app/ahp.py` are hand-constructed seed judgments approximating the proposed fresher/experienced priorities. They are not expert-approved, and the resulting eigenvector weights need not equal the requested percentages exactly. Replace them with documented expert judgments for research claims. For n=6, RI=1.24 from the commonly used Saaty random-index table. CR <= 0.10 is a guideline, not proof of objective correctness.

## Score

With all criteria applicable: `100 * sum(w_i * R_i / 5)`. For N/A criteria, only applicable criteria are included in numerator and denominator, and remaining weights are renormalized. The score range with all six 1–5 ratings is 20–100. It is not hiring probability or verified competence.

## Taxonomy provenance

`data/education_taxonomy.json` defines the schema. The starter registry is empty because a verified, comparable source is not configured. Unknown institutions are unclassified, not penalized. Any future record should retain source URL/name, access date, geography, methodology, year, confidence and coverage notes.

## Limitations

Rule-based extraction can miss synonyms, nonstandard headings, scanned PDFs and contextual meaning. Role-fit token overlap is a separate crude estimate. Persona suggestions are exploratory and should use multiple signals and human review. ANN is excluded from baseline scoring and must not be claimed superior without independent target labels and held-out candidate-level validation.
