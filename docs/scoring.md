# Profile and scoring

How HydraJob decides what is worth your time, what was checked on real postings, and what changed
because of it. All numbers are from the live database: 25 active sources, 5,903 jobs, scored on 2026-12-06 and
scored again on 2026-12-07 after the profile update (target titles, remote in India).

## The profile

Stored in the database (Profile page, or `PUT /api/v1/profile`). A fresh database starts from
`backend/app/db/default_profile.py`.

| Field | Value |
|---|---|
| Degree | B.Tech Computer Science and Engineering, IIT Jodhpur, graduating 2027, CGPA 9.17 |
| Experience | 0.5 years (InfoEdge internship, research internship, teaching assistant) |
| Skills | Only what the resume and projects show. Nothing is added because a job asks for it. |
| Target titles, in order | Quant, Machine Learning Engineer, AI Engineer, Software Engineer, Data Analyst, Data Scientist |
| Counted as the same title | SDE, Software Developer, Software Development Engineer, ML Engineer, Applied Scientist, GenAI Engineer, Data Engineer |
| Where | India only. Onsite, hybrid and remote are all fine |
| Preferred cities | Mumbai/Bombay, Bengaluru/Bangalore, Hyderabad, Pune, Gurugram/Gurgaon, Noida, Delhi |
| Pay floor | 20 LPA |
| Remote | Within India it counts as a preferred location, scoring the same as the metro cities. Remote for another country stays capped as "abroad" |
| Excluded places and roles | None. No role is hard-excluded; non-tech titles rank low but stay visible |
| Resume | `OffCampus` PDF, uploaded and read for skills |

## How a score is made

Every job gets five component scores (0 to 100):

```
score = 0.30 * eligibility + 0.30 * technical fit + 0.20 * experience fit
      + 0.10 * role relevance + 0.10 * location
```

Then three rules can only lower it:

| Rule | Effect | Why |
|---|---|---|
| Any hard check failed (graduation year, degree, CGPA, years of experience, work authorization, excluded place) | Ineligible, score at most 40 | A role you cannot apply to is not "high relevance" however well the skills fit |
| Onsite outside India, or remote for another country only | At most 64 (`ABROAD_SCORE_CAP`) | You want India. They stay visible as "review". |
| Stated pay below your floor | At most 69 (`PAY_BELOW_FLOOR_SCORE_CAP`) | Flagged in the concerns |
| Title unlike any preferred role (recruiting, sales, strategy ...) | At most 54, "low relevance" (`ROLE_MISMATCH_SCORE_CAP`) | Role relevance is only 10% of the score, so it could not stop a non-engineering role reaching 90 |

Bands: 85+ high priority, 70+ good, 55+ review, below that low relevance.

Constants live at the top of `backend/app/services/matching/scorer.py`, so they are easy to tune.

### Location

Each location becomes one of seven categories, and the category sets the location score:

| Category | Score | Example |
|---|---|---|
| Preferred city | 100 | "India - Bangalore", "Gurgaon", "Delhi, India \| Mumbai, India" |
| India remote | 100 | "Remote - India", "India (Remote)" (same as a preferred city) |
| India, other city | 65 | "Chennai, India", "Gift City" |
| Remote, country not stated | 60 | "Remote" |
| Unknown | 45 | "Multiple Locations" |
| Remote, another country | 15 | "Remote - US", "Ontario - Remote" |
| Onsite abroad | 15 | "New York", "Sao Paulo", "Nashville, TN" |

Spelling variants are handled (Bombay/Mumbai, Bangalore/Bengaluru, Gurgaon/Gurugram), accents are
ignored ("São Paulo"), and a job listed in both India and abroad counts as India.

### Target titles

Role relevance (10% of the score) compares the job title with the six target titles. A title that
contains a target title, or one of its close variants as whole words, is a match and scores 95 for
Quant, 95 for Machine Learning Engineer, then 93, 91, 89 and 87 down the list. That is the order of
preference; all six stay "relevant". Variants live in `ROLE_VARIANTS` in `scorer.py`:

| Target title | Counts as the same title |
|---|---|
| Quant | Quantitative / Quant Researcher, Developer, Analyst, Engineer, Trader; Algorithmic Trading Engineer or Developer; Trading Systems Engineer; Low Latency or HFT Software Engineer. Interns and new grads included. Software engineering titles at a quant firm (see below) |
| Machine Learning Engineer | ML Engineer, Applied Scientist |
| AI Engineer | GenAI / Gen AI / Generative AI Engineer, AI/ML Engineer, LLM Engineer |
| Software Engineer | SDE, Software Developer, Software Development Engineer |
| Data Analyst | |
| Data Scientist | Data Engineer |

#### Quant

Quant matches only quant-specific titles (`app/services/matching/quant.py`). There is no word
overlap rule for it, so a bare "Analyst", "Trader", "Risk Analyst" or "Operations" title never
inherits the quant score; this is the same mistake the plain "Analyst" match made for Data
Analyst. "Quantitative Risk Manager" and "Quantum Software Engineer" do not match either.

A **quant firm** is a company whose industry mentions "quant" (the seeded "Quantitative Finance":
Jane Street, Optiver, IMC, Hudson River Trading, Jump Trading, Tower Research Capital, D. E. Shaw,
Quadeye). Two things follow:

- Their software engineering titles (Software Engineer, Software Engineer (Trading), Core Developer,
  SDE, Developer, interns included) count as quant and score 97. Elsewhere "Core Developer" gets only
  the technical floor and "Software Engineer" scores as Software Engineer (91).
- **Company-category bonus:** a quant role at a quant firm gets +5 on the overall score
  (`QUANT_FIRM_BONUS`), added before the caps, so ineligible, abroad, pay-below-floor and
  role-mismatch limits still apply. It is shown in the strengths ("Quant role at a quant firm").
  Tower's Quantitative Analyst in Gift City went from 81 to 91 (high priority) because of it.

On 2026-12-07 the Quant family changed the scores of only 16 stored jobs, all upwards, and one
position in the top 20 (Tower's Quantitative Analyst, now third). The reason is that 94 of the 95
non-ineligible quant-tier jobs are abroad (Jane Street, Jump, Hudson River and Tower in New York,
London, Hong Kong, Singapore, Chicago ...), so they rise to the abroad cap of 64 and stay "review".
The Optiver Mumbai quant role is a Lead role and ineligible. Quant openings in India are rare in
the scanned data; Tower's Gift City role is the one that qualifies.

Anything else is scored by word overlap, with a floor for plainly technical titles. A title like
Recruiter, Sales or Business Strategy still hits the low-relevance cap (54), so it ranks low but
stays visible. The saved searches in `config/job_searches.yaml` use the same six families (the quant search covers
2027 new grad and internships, India only), with
India-only locations and no bare "Remote" (which would also match "Remote - US").

### Experience and seniority

- Years are read from phrases like "3+ years of non-internship professional software development
  experience", "experience of 4+ years", "5-7 years experience". Up to 12 words may sit between
  "years" and "experience".
- If a posting gives several figures, the smallest wins ("3 years, or 1 year with a Master's").
- Figures marked preferred, a plus, or ideal are ignored, and so are statements about the company
  ("our founders have 20 years of experience").
- With no years stated, a senior-looking title counts as a 3-year requirement: Senior, Sr., Staff,
  Principal, Lead, Manager, Director, Head, Architect, Experienced, or a trailing II/III/IV.
  "Member of Technical Staff" is not treated as senior.
- "Intern" means intern, interns or internship, never "International".

### Pay

Only text that names a currency, LPA, lakh or crore counts. Foreign amounts are converted at fixed
rough rates, just enough to tell whether a range is far above or below 20 LPA. Perks and marketing
are ignored: stipends, allowances, bonuses, loan sizes, "raised $150 million", "customers 1,000 to
5,000 employees". Internship stipends are never compared with the floor.

### Skills

Skills the job names that you have are "matched". Skills it names that your profile does not show
are listed as "missing/unconfirmed" in the concerns. Nothing is ever assumed.

## What the 20-evaluation check found

I scored all 5,903 jobs offline, sampled across the categories, and read the postings behind them.
The first pass found real problems; each one became a fix with a regression test.

| Found | Fix |
|---|---|
| Amazon "Senior SDE" and "SDE II" scored 96 and "eligible": "3+ years of non-internship professional software development experience" was not read | Longer phrases and seniority titles (above) |
| "Senior Applied Scientist, Search Relevance **International**" passed as an internship | Whole-word intern match |
| Business Strategist, GTM Strategy, Recruiter and Account Executive roles scored 85 to 90 | Role-mismatch cap, prefix matching ("quant" = "quantitative"), engineering-title floor, generic words ignored ("development", "data", "research") |
| Onsite roles in the US and Europe ranked next to Bengaluru roles | Abroad cap, many more foreign cities and US states recognised |
| Pay: "$1,500 per year" learning stipend, "loans up to 5 lakh", and "customers 1,000" (read as "rs 1,000") all became "below your floor" | Perk and marketing filter, word boundary before currency words |
| "Unable to sponsor" boilerplate marked India roles as US-restricted | Only applies outside India, unless the job's own authorization field says so |
| MongoDB, Stripe, Jump, HRT and Tower each showed one job instead of 80 to 750 | Link `?gh_jid=` is the job id on company-hosted Greenhouse pages and was being stripped, merging whole boards. Fixed. |
| Adding Data Analyst as a target made every "Analyst" title (Payments, Procurement, Risk, Oracle Functional, Quantitative) score 79 to 96 on 2026-12-07 | "Analyst" alone is now a generic word; only the whole title "Data Analyst" matches |

### The 20 evaluations, after the fixes

| # | Role | Where | Score | Result | What it shows |
|---|---|---|---:|---|---|
| 1 | IMC, Site Reliability Engineer | Mumbai | 89 | Eligible, high priority | Preferred city, skills match, Kubernetes flagged as unconfirmed |
| 2 | Amazon, Applied Scientist I (BRP) | Bengaluru | 85 | Uncertain, high priority | The posting states no degree or years, so eligibility stays "uncertain" rather than "eligible" |
| 3 | Sarvam AI, Platform Engineer, AI Infrastructure | Bengaluru, Chennai | 79 | Uncertain, good | Kubernetes flagged |
| 4 | Sarvam AI, ML Ops Engineer | Delhi | 81 | Uncertain, good | vLLM, Docker, fine-tuning match; Kubernetes flagged |
| 5 | Rubrik, Sales Specialist, Unstructured Data | India/ASEAN | 54 | Low relevance | India city rank, but a sales title |
| 6 | Rubrik, Sales Specialist, Identity | India | 54 | Low relevance | Same |
| 7 | Meesho, Recruitment Coordinator (Trainee) | Bangalore | 54 | Low relevance | Preferred city does not rescue the wrong kind of job |
| 8 | Salesforce, Account Executive | Gurgaon | 54 | Low relevance | Same |
| 9 | Amazon, Oracle Applications Functional Analyst | Hyderabad | 54 | Eligible, low relevance | Eligible on paper, wrong job family |
| 10 | OpenAI, Robotics Test Engineer | San Francisco | 64 | Review (capped) | Skills fit, onsite abroad |
| 11 | Anthropic, Research Engineer / Scientist, Alignment | San Francisco | 64 | Review (capped) | Same; pay in range |
| 12 | Anthropic, Research Counsel | San Francisco | 54 | Low relevance | A legal role, not research |
| 13 | Meesho, Executive Assistant | Bangalore | 40 | Ineligible | Years of experience required |
| 14 | Amazon, SDE, RBS Tech | Bengaluru | 40 | Ineligible | "Non-internship professional experience" requirement |
| 15 | Tower Research, Quantitative Developer | Gurgaon | 40 | Ineligible | "Minimum of 2 years" stated. The "25+ year track record" about the firm was ignored. |
| 16 | MongoDB, Senior Manager, Regional Employee Experience | Gurugram | 32 | Ineligible | Degree level and years |
| 17 | Amazon, Data Scientist, EU Prime Marketing Analytics | Bengaluru | 40 | Ineligible | Master's required |
| 18 | Airbnb, Senior Support Specialist, Premium | Gurugram | 40 | Ineligible | Pay ₹10.9 to 13.4 LPA, below the 20 LPA floor, flagged |
| 19 | MongoDB, Technical Services Engineer | Bengaluru | 69 | Uncertain, review | C#, AWS, Java, MongoDB and GCP flagged as unconfirmed |
| 20 | Tower Research, Experienced Quantitative Trader | Multiple locations | 40 | Ineligible | "Experienced" in the title; this scored 78 "good" before the fix |

Rows 1, 4 and 19 moved down a few points on 2026-12-07: titles outside the five targets no longer
get the points the older, longer list of preferred roles (Backend, Research, Quant ...) gave them.
Nothing else in the table changed.

### Where the whole set landed

| | Jobs |
|---|---:|
| Ineligible | 4,450 |
| Low relevance | 718 |
| Review | 700 |
| Good | 24 |
| High priority | 13 |

Of the 37 good or high priority jobs, 35 are in India; the other two (Stripe front-end roles) list no
location. 4,450 ineligible is most of the set because
most postings are senior or abroad, and a student with 0.5 years of experience fails "N+ years"
almost everywhere; the interesting part is the 38 at the top.

Workday descriptions were added on 2026-12-07 (Salesforce, 254 postings). With the text available, the experience 
check now fails senior roles that the title alone had let through: ineligible went from 4,401 to 4,450 and low 
relevance from 768 to 718, for example Salesforce's "Software Engineering PMTS" (12 years required) went from 75 to 
ineligible.

Only 22 jobs are plainly "eligible"; 1,472 are "uncertain". That is deliberate: most postings do
not state a degree, year or years of experience, and the scorer does not guess.

Pay is stated in only about a quarter of postings (1,547 meet the floor, 1 is below it, 4,157 say
nothing). The one below-floor case is Airbnb India. Amazon, Sarvam and the Indian trading firms
rarely publish pay, so for most Indian roles "pay unknown" is the honest answer.

## Rules versus a local model (Ollama)

Eight of the 20 were scored again with `qwen2.5:7b-instruct` through Ollama on this laptop's CPU
(Intel i5-1240P, no discrete GPU), capped at 8 threads.

| Job | Rules | Ollama |
|---|---:|---:|
| IMC, Site Reliability Engineer | 89 | 79 |
| Amazon, Applied Scientist I (BRP) | 85 | 76 |
| Sarvam, Platform Engineer, AI Infrastructure | 79 | 76 |
| Sarvam, ML Ops Engineer | 81 | 74 |
| Rubrik, Sales Specialist, Unstructured Data | 67 | 54 |
| Amazon, Oracle Applications Functional Analyst | 54 | 54 |
| Anthropic, Research Engineer, Alignment | 64 | 64 |
| Amazon, SDE, RBS Tech (ineligible) | 40 | 40 |

(The rules column is from the run just before the final role-relevance tweak; the rules now give
Rubrik 54.)

What the comparison showed:

- **Ranking barely changes.** The same jobs end up at the top, and the model's ineligible answer
  is overridden by the rule engine anyway: eligibility is always decided by the rules.
- **The model is stricter on experience** (it gave 60 to 75 where the rules gave 98 for a posting
  with no stated requirement), so its scores run 3 to 13 points lower.
- **It reads the job better.** It listed requirements the keyword list has no word for (GPU
  scheduling, reinforcement learning, Triton, "Oracle e-Business Suite") and rated the sales
  role as irrelevant, which the rules now do too after the role-relevance fix.
- **Its "missing skills" are free text.** They include phrases such as "complex shared
  codebases", not skills you could verify against your profile.
- **It is slow here.** 2 to 3 minutes per job (average 146 s), CPU near 60% for the whole run.
  6,000 jobs would take about 10 days, so it cannot be the default.

Decision: the rule engine scores everything. Use Ollama as a second opinion on the few jobs you
are about to act on (`refresh --use-ollama` only evaluates new jobs, so keep daily runs small).
If Ollama is down, the evaluation falls back to the rules and says so.

## Tuning and repeating the check

Every tuned behaviour has a test: `test_experience_detection.py`, `test_score_caps.py`,
`test_salary.py`, `test_locations.py`, `test_dedup_index.py`.

To redo the check after a change, score the stored jobs in-process with `evaluate_job` (it only
needs the API's job, profile and resume records; nothing is written to the database), then read
a sample of each category against its posting. That keeps thousands of evaluations and tasks out
of the live database while the rules are still being tuned.
