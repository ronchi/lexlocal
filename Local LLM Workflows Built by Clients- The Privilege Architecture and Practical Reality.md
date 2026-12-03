# Ron:

> What are the prospects for local LLM usage (via Ollama, LLM Studio and the like) for legal work by clients rather than attorneys?  Specifically, what is the potential for custom-made code (via, for example, Claude Code) to make custom workflows for particular legal matters by clients for execution on a local model that comes within the "expectation of privacy" loophole in Heppner?  In essence, could a client have Claude Code create an agentic workflow using open source tools that operate locally on the client's personal computer?  How would that affect the practice of Law for lawyers?

# Claude:

This is genuinely uncharted legal-technological territory, and your question cuts right to the most interesting fault line in legal AI right now. Let me work through it analytically.

---

## Local LLM Workflows Built by Clients: The Privilege Architecture and Practical Reality

### 1. What *Heppner* Actually Left Open

The *Heppner* ruling did not foreclose AI-assisted legal work by clients. It identified three failure points — no attorney involvement, no confidentiality in the platform's terms, and no counsel direction. Each can theoretically be addressed. The most legally interesting one for your question is the confidentiality prong.

Locally hosted models — Llama, Mistral, open-weights models running on a firm's own hardware — eliminate the third-party disclosure problem because the model never communicates with a vendor. They are an attractive option for privileged work, with the trade-offs being capability, infrastructure, and IT overhead.

Private AI that runs locally and redacts sensitive content before any cloud call is architecturally the way through the confidentiality problem Heppner identified. Running AI entirely on a device means the prompt, the client data, and the AI output never leave the device, which removes the third-party AI platform problem at the architecture level.

So yes: a client who runs Ollama locally, with no cloud calls, has an architecturally strong argument that the confidentiality prong is satisfied. The data never touches a third party. There is no privacy policy reserving training rights. There is no government subpoena vector to a cloud provider. The *Heppner* court's specific reasoning — that Anthropic's policy "reserved the right to disclose data to governmental regulatory authorities" — simply does not apply.

---

### 2. The Technical Feasibility of Client-Built Agentic Workflows

Your question about Claude Code generating custom agentic workflows for clients is technically sound right now. The stack is entirely available with open-source components:

- **Ollama** as the local inference server (supports Llama 3.3 70B, DeepSeek-R1, Mistral, Qwen 2.5 — all capable of document-level legal reasoning)
- **LangChain or LlamaIndex** for RAG orchestration against a client's own documents
- **ChromaDB or LanceDB** as the local vector store (no cloud required)
- **Python agents** (LangGraph, CrewAI, AutoGen) for multi-step workflow chaining
- **Docling or PyMuPDF** for PDF ingestion
- **Gradio or a local Flask UI** for a non-technical interface

Claude Code could absolutely generate this entire stack from a description of the legal matter type. The resulting system would run entirely on the client's hardware, process only the client's documents, and never make an outbound network call. Hardware requirements are modest: a Mac Mini M4 Pro with 64GB RAM running Llama 3.3 70B is capable of real legal drafting work that "gets it right much more often" than smaller models. That's a $1,200 machine.

---

### 3. The Remaining Heppner Problem: The Attorney Direction Prong

Here is where your analysis needs to be careful. Solving the confidentiality prong with local deployment does not automatically solve the privilege problem. The *Heppner* court found that the communications were not confidential because Heppner used a public third-party platform — but it also found separately that Heppner did not communicate with the AI for the purpose of obtaining legal advice because he did not do so at the direction of counsel.

This creates a two-layer problem for client-built local workflows:

**Attorney-client privilege** requires an attorney in the loop directing the use. A client running a local Ollama workflow entirely without counsel involvement cannot claim attorney-client privilege regardless of the confidentiality architecture, because privilege belongs to the attorney-client relationship, not to the secrecy of the tool.

**Work product doctrine** is more promising for clients. Work product protects materials prepared in anticipation of litigation, and it extends to clients, not just attorneys. A client who builds a local RAG pipeline to analyze contracts or prepare a litigation strategy document — even without counsel direction — may have a stronger work product argument than Heppner had, particularly if the workflow is designed specifically in anticipation of a legal dispute. This is genuinely unsettled post-*Heppner* territory.

Communications by non-lawyers asking AI tools for what would otherwise appear to be legal advice are not protected communications and likely discoverable — and that may even extend to a private LLM sitting behind a corporate firewall. That last clause is the cautionary signal: the *Heppner* court's reasoning on the attorney direction prong reaches further than just cloud platforms.

---

### 4. The Unauthorized Practice of Law Problem

This is the structural brake on the entire scenario. The percentage of lawyers calling AI a major threat to the unauthorized practice of law rose to 50% in 2026 from 36% in 2025. The concern is real, but the UPL analysis for self-help tools is more nuanced than bar associations typically admit publicly.

UPL rules generally prohibit *another person* from practicing law without a license. A person acting *pro se* — representing themselves — is not committing UPL by using any tool, however sophisticated, to assist their own legal matters. The issue arises only when the AI workflow is deployed to assist *someone else's* legal matter without attorney supervision. A global survey of unauthorized practice of law rules found that a framework is needed to certify the use of legal AI assistants by unrepresented litigants — the existing UPL rules were not designed for AI systems that can perform functions traditionally reserved for licensed attorneys.

So a client who builds a Claude Code-generated Ollama workflow to manage their own contract negotiations, compliance monitoring, or litigation preparation for matters where they are self-represented is almost certainly not violating UPL rules. The moment that same workflow is offered as a service to others, the analysis changes entirely.

---

### 5. Practical Capability Assessment

The honest answer on current model capability for legal work:

**Strong enough today** (locally): contract clause extraction and analysis, NDA red-flagging, document summarization, deposition preparation question generation, timeline construction from documents, privilege log drafting, research question framing.

**Marginal locally, requires cloud-scale models**: complex statutory interpretation requiring multi-step reasoning across many authorities, jurisdiction-specific nuanced advice, adversarial brief writing at a quality level that would survive professional scrutiny, hallucination-free citation.

The capability gap between a local 70B model and Claude Opus or GPT-4o is real and meaningful for legal work. Claude's 200,000-token context window can process 500+ page documents in a single session — a capability that local models don't yet match at the same quality level. A client choosing local deployment is making a real trade-off: gain in confidentiality protection, loss in output quality and context capacity.

---

### 6. How This Affects the Practice of Law for Attorneys

The aggregate effect of technically sophisticated clients building local AI workflows operates on several vectors, and the net impact on the legal profession is adverse in some practice areas and neutral-to-positive in others.

**Practice areas most exposed to client self-help displacement:**

- Routine contract review and redlining for recurring transaction types (NDAs, vendor agreements, SaaS MSAs) — these are already template-driven and highly automatable
- Simple entity formation, operating agreements, basic employment agreements in low-stakes matters
- Consumer debt defense, small claims strategy
- Landlord-tenant matters in jurisdictions with limited legal aid
- Pro se family law in straightforward dissolution matters
- Immigration forms and preparation for routine petitions

These are disproportionately the access-to-justice segment of the market — matters that were previously handled either by legal aid or by solo and small-firm practitioners on thin margins.

**Practice areas insulated from client self-help:**

- Litigation requiring court appearances and credentialed representation
- Complex multi-party transactions where the other side has counsel
- Regulatory matters before agencies requiring licensed practice
- IP prosecution before the USPTO
- Criminal defense
- Tax controversy

**The net structural effect** is a compression of the middle of the market — the attorney who handles routine transactional work at volume faces client self-help from above (technically sophisticated corporate clients) and from below (individuals who can now get competent-enough AI assistance for simple matters). The attorneys most insulated are those whose work is irreducibly relational, adversarial, or requires court credentialing.

**The second-order effect on the attorney-client relationship** is arguably more significant than the direct displacement. A client who arrives with a Claude Code-generated document analysis, a pre-built contract comparison, or a regulatory compliance audit already completed has fundamentally changed the attorney's role in that engagement. The attorney is no longer the information asymmetry holder. The value being purchased is judgment, strategy, and accountability — not the legwork. This is already happening in corporate legal departments pulling work back from outside counsel. The local LLM workflow scenario extends that dynamic to individuals and small businesses who previously couldn't afford the tools to do it.

---

### Bottom Line for Your Planning

The scenario you've described — a client using Claude Code to generate a local Ollama agentic workflow for their own legal matters — is technically feasible today, privilege-architecturally cleaner than cloud alternatives, UPL-compliant for self-represented matters, but still carries meaningful privilege risk on the attorney direction prong for any matter where litigation is anticipated. The work product angle is the most defensible theory for an unrepresented client using a purely local stack, and it has not been tested post-*Heppner*.

The practical adoption curve for this scenario is steeper than for cloud tools, but the technical sophistication required is dropping fast. Claude Code generating the full stack from a matter-specific prompt is already within reach for a technically capable client. Within two years, there will likely be packaged open-source distributions — essentially "legal matter operating systems" — that abstract away the infrastructure and let a non-technical user deploy a local legal AI environment with minimal configuration. When that happens, the access-to-justice and legal market disruption implications become acute.
