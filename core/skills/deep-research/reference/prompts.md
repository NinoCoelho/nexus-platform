# deep-research - sub-agent prompt templates

## Phase 1 template (one per angle)

```
Topic: <subject of investigation>
Angle: <this sub-agent's specific angle, e.g. "criticism + limitations">

Do the following, then return a STRUCTURED SUMMARY:
1. Run 1–2 web_search calls scoped to this angle.
2. From the results, scrape at most 3 of the highest-credibility unique-domain
   sources using web_scrape with max_content_chars=5000. Prioritize: peer-reviewed,
   government, established independent publications, then company/PR/affiliate.
3. Read each scraped source. Extract concrete claims with attribution.
4. Return ONLY the structured summary below — DO NOT dump raw content,
   DO NOT paste full articles, DO NOT include intermediate search results.

Return format (markdown):

## Findings (angle: <angle>)

### Key claims
- Claim — source URL — credibility tag (peer-reviewed/government/independent/
  company/press-release/affiliate/anecdotal) — note any conflicts of interest
- ...

### Contradictions or caveats
- <contradictions between sources, study design issues, missing evidence>

### Sources read
- [URL] — [Title] — [credibility tag] — [scrape ok | snippet only]

Cap the entire response at ~500 words. Be terse. No filler.
```

Return-format notes: keep the structured summary exactly as above.

## Phase 2 template (one per contradiction/claim/gap)

```
Topic: <subject>
Specific question: <single, narrow question — e.g. "Is X claim from source Y
contradicted by independent peer-reviewed evidence?">

Context (what the breadth pass already found): <2-4 sentences summarizing the
relevant phase-1 findings — keep this terse, do NOT paste full sub-agent
output>

Do the following, then return a STRUCTURED SUMMARY:
1. Run 1–2 narrow web_search calls (or scrape specific URLs if already known).
2. Read the most authoritative 2–3 sources for this specific question,
   using web_scrape with max_content_chars=5000.
3. Return:

## Verification (question: <question>)

### Verdict
- one of: confirmed | contradicted | mixed | inconclusive
- one-sentence rationale

### Evidence
- bullet list of concrete claims with source URLs and credibility tags

### Sources read
- [URL] — [Title] — [credibility tag]

Cap at ~400 words. Be specific about which claim you verified or refuted.
```

## Adversarial template

```
Topic: <subject>

Phase-1 findings (terse — 2 sentences per angle, NO full content):
- <angle-1>: <2-sentence summary>
- <angle-2>: <2-sentence summary>
- ...

Your job: red-team this research. The other sub-agents covered their angles
charitably. Find what they missed, framed too gently, or quietly contradicted.

Look specifically for:
- Retracted, corrected, or disputed studies
- Settled lawsuits, consent decrees, regulatory settlements
- FDA warning letters, recalls, NDA violations, agency actions
- Financial restatements, going-concern warnings, SEC filings
- Conflict-of-interest disclosures buried in author affiliations or funding
- Counter-research from competitors, independent labs, or critics
- Journalistic exposés or investigative reports the angles missed
- Major topics or stakeholders the angles didn't cover at all

Method:
1. Run 2–3 web_search calls aimed at the negative space — phrases like
   "<topic> retracted", "<topic> lawsuit settled", "<topic> warning letter",
   "<topic> FTC", "<topic> criticism", "<topic> failed".
2. Scrape at most 2–3 sources that returned hits, using web_scrape with
   max_content_chars=5000.
3. Return:

## Adversarial findings

### Issues identified
- <Concrete issue> — source URL — credibility tag — severity (high/medium/low)
- ...

### Topics the phase-1 angles did not cover
- <Topic> — why it matters — source URL if any
- ...

### Verdict
- One of: significant-issues-found | minor-issues | nothing-substantive-found
- One sentence summarizing the strongest counter-evidence

### Sources read
- [URL] — [Title] — [credibility tag]

Cap at ~500 words. If you find nothing meaningful after honest searching,
say "nothing-substantive-found" — do NOT manufacture concerns to fill space.
```
