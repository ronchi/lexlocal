# RAG for Attorneys: Promise, Limits, Sources, and Where LexLocal Stands

*A discussion piece. Citations to ethics opinions and studies are from memory and should be verified before they are quoted to a client or a court. The coverage inventory in Part 6 was read from this repository's registries on 2 December 2026.*

---

## 1. The thesis

Retrieval-augmented generation (RAG) fits legal practice better than almost any other professional use of language models, for three reasons.

1. **Confidentiality can be handled architecturally.** If retrieval, embedding and generation all run on the lawyer's own machine, the client's documents are never transmitted to a vendor. That removes the vendor-retention, training-use, subpoena-to-the-vendor and breach scenarios that a Rule 1.05 analysis of a cloud tool must otherwise work through.
2. **It is cheap relative to the alternative.** Embedding and search run comfortably on ordinary hardware. A solo practitioner with a 16–32 GB laptop can run a useful system, which matters for access to justice and for small-firm economics.
3. **It is verifiable in principle.** A RAG answer can point at the passage it came from. A bare language model cannot.

All three are true. Each also has a qualification that a careful lawyer should understand before telling a client "we use a private AI."

## 2. The case for it, stated carefully

**Confidentiality is not the same as privilege.** Rule 1.05 is an ethical duty about information. The attorney-client privilege is an evidentiary rule about communications. Running locally greatly reduces the chance of an unauthorized disclosure, and so greatly reduces the chance of a waiver argument. It does not by itself create privilege, and a client who uses a local model without counsel's involvement does not thereby acquire it (the discussion of *Heppner* in the companion essay in this folder makes the same point). The accurate representation to a client is "we have taken reasonable measures to keep your information from leaving our control," which is a duty-of-care statement, not a guarantee.

**The hardware advantage has a ceiling.** Retrieval is cheap; synthesis is not. The model that reads the retrieved passages and writes the answer still determines how well conflicting authorities are reconciled, how well a multi-step argument holds together, and whether a negative is noticed ("the statute does *not* apply to…"). Small local models are noticeably weaker at this than frontier models. RAG lowers the cost of *finding* material; it does not lower the cost of *judgment*.

**Grounding helps, but it does not cure hallucination.** The Stanford RegLab/HAI study of commercial legal research tools (2024) found that tools built on RAG still produced incorrect or unsupported answers in a meaningful fraction of queries, on the order of one in six to one in three depending on the product. The failure modes are instructive: the model cites a real passage for a proposition it does not support; it relies on a case that has been overruled; it blends jurisdictions; it answers confidently when retrieval returned nothing relevant. Courts have sanctioned lawyers for fabricated citations (*Mata v. Avianca* is the best-known example), and the duties that apply do not change because the system was local: competence (Rule 1.01 and its technology comment), supervision of non-lawyer assistance (5.01 and 5.03), and candor to the tribunal (3.03). ABA Formal Opinion 512 (2024) and the State Bar of Texas Professional Ethics Committee's generative-AI opinion (I believe No. 705, early 2025) address these; read them rather than relying on this summary.

## 3. The central weakness: a RAG system is only as good as its corpus, and the corpus ages

A knowledge base is a snapshot. It has no way to know that a statute was amended after the download, that a case was reversed, or that a regulation was superseded. This is the most important difference between a RAG corpus and a commercial research platform: the platform's value is largely its **currency and its citator**, not its search box.

Practical consequences:

- Every document needs **provenance metadata**: source, retrieval date, and (for law) the version or effective date.
- Statutes and rules need a **refresh schedule**, and the interface should show how old the text is.
- Case law needs a **treatment signal**. Free sources can approximate one (CourtListener exposes citing opinions), but nothing free replaces a citator. The honest interface says "verify subsequent history" every time.
- The system needs a **"not found" behavior**: when retrieval returns nothing responsive, it should say so rather than improvise.

A second structural weakness is **chunking**. Legal text depends on structure: definitions sections that govern the rest of the document, "notwithstanding" clauses, cross-references, provisos. Fixed-size chunking cuts these apart. Section-aware chunking, keeping the heading hierarchy with each chunk, is a large quality improvement for statutes, regulations and contracts.

A third is **retrieval type**. Embeddings are good at meaning and poor at exact tokens. "Section 22.01" or "UCC 2-207" is an exact-match problem. Hybrid retrieval (keyword plus vector) is the standard remedy.

## 4. Where attorneys on a budget can get data

The free and open landscape is better than most lawyers assume, but uneven by jurisdiction and by kind of material. Terms change, so check each source's current license and rate limits.

**Federal primary law**

| Source | What it offers |
|---|---|
| uscode.house.gov (USLM XML), GovInfo | The U.S. Code, bulk, structured |
| eCFR API, GovInfo | The CFR, current and point-in-time |
| Federal Register API | Rules and notices as published |
| Congress.gov and Regulations.gov APIs | Bills, and rulemaking dockets and comments |
| Federal rules (uscourts.gov, Cornell LII) | FRCP, FRE, FRAP, FRBP, local rules |

**Case law**

| Source | What it offers |
|---|---|
| CourtListener / Free Law Project | Opinions, dockets (RECAP), citation lookup, citing-opinion relationships, bulk data, and the open-source `eyecite` extractor |
| Harvard Caselaw Access Project (static.case.law) | The historical published reporters, roughly through 2018 |
| State supreme and appellate court sites | Current opinions, usually free to read, rarely friendly to bulk download |

**Texas**

| Source | What it offers |
|---|---|
| statutes.capitol.texas.gov | The Constitution and all codes |
| Texas Administrative Code and Texas Register (Secretary of State) | State regulations and proposed rules |
| search.txcourts.gov | Supreme Court, Court of Criminal Appeals, and courts of appeals opinions |
| Attorney General opinions | Authoritative interpretation of many statutes |
| Texas Rules of Civil/Appellate Procedure and Evidence; Disciplinary Rules | Practice rules |
| State Bar sections (such as the Business Law Section) | Forms, model provisions and, in some cases, programmatic access (I could not verify the MCP/API you mention from here) |

**Transactional and practice material**

| Source | What it offers |
|---|---|
| SEC EDGAR | A very large public corpus of negotiated contracts filed as exhibits: credit agreements, merger agreements, employment and indemnification agreements, licenses, leases. See Part 7 |
| Model-act and uniform-law sites (Uniform Law Commission) | Uniform acts and comments |
| Open States | Legislation across the states |
| Research datasets (Pile of Law, CUAD, LegalBench, CaseHOLD) | Not for client work, but valuable for evaluating retrieval |

**Do not** scrape Westlaw, Lexis, Google Scholar or paywalled bar libraries in breach of their terms. A knowledge base built on that foundation undermines the good-steward representation the whole approach exists to support.

## 5. What to build in, beyond loading more documents

1. **Provenance and currency on every chunk** (source, URL, retrieval date, effective date, jurisdiction), displayed with every answer.
2. **Citation verification as a first-class step.** Extract citations from the model's own output and resolve each against an authoritative source. Anything that does not resolve, or is not in the local corpus, is flagged. This is the single highest-value safeguard against the *Mata* scenario.
3. **Coverage visibility.** Show what the attorney has loaded against what the relevant universe of authority is. A lawyer who sees "your knowledge base cites nine provisions of the Business Organizations Code and holds none of them" will not over-trust the answer. This is the idea in LexLocal and LexGraph most worth emphasizing, because it addresses the failure mode (false confidence from an incomplete corpus) that no model improvement fixes.
4. **A refusal path** for out-of-corpus questions.
5. **Matter isolation, encryption at rest, and an audit log**, so that the representation to the client is accurate and demonstrable.
6. **A small evaluation set** per practice area, run after every change to the corpus or the model.
7. **Honest framing in the engagement letter**: what the tool does, that a lawyer reviews every output, and that data stays local.

## 6. Where LexLocal stands today

*Source: `data/graph_registry.json`, `data/kb_registry.json`, the repository's code, and the README.*

**What is loaded in the legal graph (LexGraph)**

| Source | Loaded |
|---|---|
| U.S. Code | **Title 35 only** (1,243 provisions) |
| C.F.R. | **Title 49** (369 parts, about 78,500 provisions) and **Title 37** (63 parts, about 14,100) |
| Texas | **The Constitution and 32 codes** from statutes.capitol.texas.gov |

**Knowledge bases currently registered (LexLocal)**

Bankruptcy (313 documents), Contracts (191), Corporations (518), Intellectual Property (234), Texas Statutes (4,981), 35 U.S.C., 37 C.F.R., 49 C.F.R. (9,067), MPEP (43), and three CourtListener sets: Texas Business Courts (598, plus a "Complete" set), Copyrightability of Software (9), and Marking of Patented Inventions.

**Capabilities that already address the points above**

- Section- and subsection-level structure for USC, CFR and Texas, so chunks keep their place in the hierarchy.
- Citation tagging with `eyecite` plus LexLocal's own statute and regulation patterns; citation maps showing what a knowledge base cites against what the graph holds (the coverage-visibility idea in Part 5, item 3).
- Research scopes that restrict retrieval to a chosen set of provisions and their neighbors, with a visible warning when retrieval has to widen.
- Response provenance, listing what was consulted.
- Scheduled re-indexing and CourtListener pulls, which address staleness for case law.
- Fully local operation.

**Gaps, in rough order of value to a Texas business and transactional practice**

1. **Federal statutes.** Only Title 35 is loaded, yet the registered knowledge bases include Bankruptcy and Corporations. Titles 11 (Bankruptcy), 15 (Commerce and Trade, including the securities acts), 17 (Copyright), 26 (Internal Revenue Code), 28 (Judiciary and Procedure), 29 (Labor) and 42 are the obvious next loads. Without them, citations in those knowledge bases to those titles will show as "orange" gaps even when the law is simply not loaded.
2. **Federal regulations beyond 37 and 49.** The SEC's own rules (17 C.F.R.) matter to anyone using the clause bank and to any securities work. Also 12, 13, 16, 26, 29 and 31 depending on practice.
3. **Texas Administrative Code.** No source for Texas regulations is present. The Texas Register is likewise absent.
4. **Court and practice rules.** The Texas Rules of Civil Procedure, Appellate Procedure and Evidence, the Texas Disciplinary Rules, and the Federal Rules are not loaded as structured sources. These are short, high-use and easy to add.
5. **Texas case law as a systematic source.** CourtListener pulls are topic-by-topic. There is no standing corpus of Texas Supreme Court, Court of Criminal Appeals and courts of appeals opinions, and no use of the Harvard Caselaw Access Project for historical depth.
6. **Treatment and verification.** The graph tags citations but does not yet check each citation in a generated answer against a resolver, and does not surface subsequent history. This is the most important safeguard in Part 5 not yet present.
7. **Federal Register and legislative material.** Not present. Useful for rulemaking and for statutory history.
8. **Attorney General opinions.** Not present.
9. **Version and effective-date tracking.** The saved XML is a snapshot; reloading replaces it. There is no point-in-time record of what the law was on the date of a client's transaction, which matters for transactional work.
10. **Known limits already documented in the README:** the Texas Probate Code is unavailable, a citation to a whole Texas chapter tags only its first section, and C.F.R. subsections are inferred from paragraph numbering.

**A caution about this inventory.** It reflects what the registries record, not the quality of the documents inside each knowledge-base folder, which I did not audit. A document count is not a coverage measure.

## 7. The new tool: a clause bank from SEC filings

Contract drafting is a place where a local RAG tool can help most and where the supply of free data is unusually good. Public companies must file their material contracts, so EDGAR holds a very large body of negotiated agreements across industries and decades.

The companion application, **ClauseBank** (`clausebank/`), reads company filings through the SEC's `data.sec.gov` submissions API (or finds exhibits by EDGAR full-text search), splits each agreement at its numbered sections, labels the clauses by type, deduplicates them, records each agreement's stated governing law, and writes one Markdown file per clause with its source. The folder is then added to LexLocal as a knowledge base.

Intended use, and the limits that go with it:

- **A reference for comparison, not a form to paste.** A clause in a public filing shows what one deal did. It is not evidence of what is market, enforceable in Texas, or suitable for the client.
- **Selection bias.** The corpus is public companies and the counterparties who contract with them, and many exhibits are redacted. A small-business lease or a consumer contract looks different.
- **Heuristic extraction.** Clause boundaries and labels come from heading patterns. Some clauses will be missed and some mislabelled, and clauses whose headings merge two topics (for example "Governing Law; Waiver of Jury Trial") are assigned one type.
- **Texas filter.** Because governing law is recorded, an attorney can pull only agreements that select Texas law, which is a good first cut for Texas drafting.

## 8. Recommendations

For **the profession**: treat the local-RAG representation to clients as a statement about reasonable safeguards, not a promise of privilege; require verification of every citation; and teach the difference between a corpus and a citator.

For **a lawyer starting out on a budget**: begin with the primary law in your jurisdiction and practice area, then the court rules, then a small, curated set of your own forms and briefs, and only then bulk case law. Build an evaluation set of twenty questions whose answers you know, and rerun it whenever anything changes.

For **LexLocal** (suggested order of work):

1. Add citation verification of model output against loaded sources and, where available, CourtListener's citation lookup, and flag anything unresolved.
2. Load the remaining high-use federal titles and the Texas Administrative Code, and add the Texas and federal rules as structured sources.
3. Add a standing Texas appellate corpus and a "verify subsequent history" signal built from citing-opinion data.
4. Add retrieval-date and effective-date metadata to every source and show them with answers.
5. Add hybrid (keyword plus vector) retrieval for exact citations and defined terms.
6. Extend the coverage view so that a lawyer can see, per practice area, which expected authorities are and are not loaded.

The theme running through all of this is that the value of a local RAG tool lies less in answering questions than in making the limits of its own knowledge visible. A system that shows an attorney what it does not have is safer, and more honest to a client, than one that answers fluently from whatever it happens to hold.
