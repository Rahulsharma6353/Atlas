"""Autonomous continuous learner and night-shift trainer for Atlas.

Autonomously trains Atlas overnight across world-class creators (Alex Hormozi, GaryVee,
Naval Ravikant, Ali Abdaal, Andrew Huberman, Tim Ferriss, Chris Voss) and high-impact skills
(Autonomous Agent Architectures, Sales, Negotiation, Copywriting, Productivity Systems).
All knowledge is distilled into the local Obsidian Vault and indexed in SQLite FTS5,
ensuring model-independent, persistent intelligence.
"""
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import web_research

CURRICULUM = [
    # --- Track 1: World-Class Business, Offers & Marketing ---
    {
        "category": "Business & Offers",
        "title": "Alex Hormozi - The Grand Slam Offer Equation",
        "query": "Alex Hormozi $100M Offers Value Equation Dream Outcome Likelihood Time Delay Effort",
        "key_concepts": [
            "Value Equation = (Dream Outcome x Perceived Likelihood of Achievement) / (Time Delay x Effort & Sacrifice)",
            "Maximizing the numerator: Paint the ultimate transformation and provide bulletproof social proof/guarantees",
            "Minimizing the denominator: Shrink the time to first win to near-zero; eliminate user friction and operational effort",
            "Offer unbundling and trim-and-stack: Break the solution into component steps and solve every sub-problem with bonuses",
            "Creating asymmetrical value: Price on value delivered rather than hours spent"
        ]
    },
    {
        "category": "Lead Generation",
        "title": "Alex Hormozi - The Core 4 Lead Generation Framework",
        "query": "Alex Hormozi $100M Leads Core 4 Warm Cold Content Ads",
        "key_concepts": [
            "The Core 4: Warm outreach (1-on-1 private), Cold outreach (1-on-1 strangers), Free content (1-to-many public), Paid advertising (1-to-many targeted)",
            "Lead Magnet Mechanics: Solve a narrow, immediate problem completely so the user eagerly buys the next step",
            "Rule of 100: Execute 100 primary actions daily (100 cold DMs/emails, 100 minutes of content creation, or $100 in ad spend)",
            "Hook-Retain-Reward: Structure every piece of outbound messaging to hook attention in 3 seconds, retain interest, and reward with immediate utility",
            "Speed to lead: Contacting inbound inquiries in under 5 minutes increases close rate by 400%"
        ]
    },
    {
        "category": "Business Models",
        "title": "Alex Hormozi - The Money Model and LTV Scaling",
        "query": "Alex Hormozi Money Model Lifetime Value Customer Acquisition Cost Cash Flow",
        "key_concepts": [
            "The Money Model: Architecture that allows you to outspend competitors on customer acquisition",
            "Upfront Cash Collection: Collect 3-12 months of contract value upfront to fund immediate reinvestment",
            "Ascension & Continuity: Structure recurring backend revenue (software, community, coaching) where churn is <3% monthly",
            "Solving the next problem: Every solved problem creates a new higher-tier problem; monetize the subsequent tier",
            "CAC to LTV Ratio: Aim for 4:1 LTV-to-CAC, with full CAC payback period under 30 days"
        ]
    },
    {
        "category": "Marketing & Attention",
        "title": "Gary Vaynerchuk - The Document Don't Create Content Engine",
        "query": "GaryVee Document Dont Create Content Pyramid Attention Economy",
        "key_concepts": [
            "Document, Don't Create: Shift mindset from striving for polished perfection to capturing authentic daily execution",
            "The Content Pyramid: Pillar Content (long-form video, podcast, research) -> Micro Content (30+ short clips, quotes, carousels) -> Social Distribution",
            "Platform-Native Creative: Context is king; adapt messaging to the unique psychology and UI of each platform",
            "Day Trading Attention: Identify underpriced attention channels before they become commoditized and expensive",
            "Brand over immediate extraction: Build disproportionate goodwill by providing 90% value before asking for transactions"
        ]
    },
    {
        "category": "Wealth & Leverage",
        "title": "Naval Ravikant - How to Get Rich and Permissionless Leverage",
        "query": "Naval Ravikant How to Get Rich Without Getting Lucky Leverage Specific Knowledge",
        "key_concepts": [
            "Four Forms of Leverage: Labor (oldest, worst), Capital (great but requires permission), Code & Media (permissionless, zero marginal cost of reproduction)",
            "Specific Knowledge: Knowledge that cannot be trained in schools; discovered through genuine curiosity and obsessive tinkering",
            "Accountability & Extreme Ownership: Build high accountability under your own name to reap equity and upside",
            "Judgment is the Ultimate Skill: In an age of infinite leverage, direction matters 100x more than raw effort",
            "Play Long-Term Games with Long-Term People: All real returns in life (wealth, relationships, knowledge) come from compound interest"
        ]
    },
    {
        "category": "Productivity Systems",
        "title": "Ali Abdaal - Feel-Good Productivity and Energy Management",
        "query": "Ali Abdaal Feel Good Productivity Play Power People Friction",
        "key_concepts": [
            "The Three Ps of Productivity: Play (make tasks intrinsically fun), Power (cultivate confidence and autonomy), People (collaborative momentum)",
            "Overcoming Procrastination: Target the root cause—uncertainty (clarify next step), fear (shrink the stakes), or inertia (5-minute rule)",
            "Sustainable Output: Energy management matters far more than time management; align deep work with biological peaks",
            "The Daily Highlight: Choose ONE critical needle-moving task per day that defines victory",
            "System over Willpower: Build environment and automated guardrails so the right action is the path of least resistance"
        ]
    },
    {
        "category": "Knowledge Architecture",
        "title": "Tiago Forte & Ali Abdaal - The Second Brain (PARA Method)",
        "query": "Tiago Forte Building a Second Brain PARA Method CODE",
        "key_concepts": [
            "CODE Framework: Capture (what resonates), Organize (for actionability), Distill (find the essence), Express (share and build)",
            "PARA Organization: Projects (short-term goals with deadlines), Areas (ongoing responsibilities), Resources (topics of interest), Archives (inactive)",
            "Progressive Summarization: Layer 1 (raw notes) -> Layer 2 (bold key passages) -> Layer 3 (highlight best bolded) -> Layer 4 (executive summary)",
            "Atomic Notes: Each note captures a single concept or insight, linked bidirectionally to compound in value over time",
            "Externalizing Cognition: Your biological brain is for having ideas, not storing them"
        ]
    },
    {
        "category": "Cognitive Performance",
        "title": "Andrew Huberman - Neurobiology of Focus and Dopamine Optimization",
        "query": "Andrew Huberman Focus Dopamine Circadian Rhythm Ultradian Work",
        "key_concepts": [
            "Ultradian Cycles: Focus naturally peaks and troughs in ~90-minute blocks; align cognitively demanding tasks to single 90-min sprints",
            "Dopamine Management: Dopamine is about anticipation, not satisfaction; celebrate the effort rather than the destination to prevent dopamine crashes",
            "Circadian Anchoring: 10-15 minutes of direct sunlight viewing within 30 minutes of waking sets cortisol spike and initiates melatonin timer",
            "Physiological Sigh: Two quick nasal inhales followed by an extended oral exhale immediately activates the parasympathetic nervous system to drop acute stress",
            "Friction & Neuroplasticity: The uncomfortable sensation of mental friction during learning is the exact trigger for synaptic remodeling"
        ]
    },
    {
        "category": "Strategic Thinking",
        "title": "Charlie Munger & Shane Parrish - Master Mental Models",
        "query": "Charlie Munger Mental Models Inversion First Principles Second Order Thinking",
        "key_concepts": [
            "Inversion: Instead of asking 'how do I succeed?', ask 'how would I guarantee total failure?' and avoid those actions relentlessly",
            "First Principles Thinking: Boil problems down to their fundamental truths and reason up from there, avoiding reasoning by analogy",
            "Second-Order Thinking: Ask 'And then what?'—evaluate long-term systemic consequences rather than immediate first-order payoffs",
            "Circle of Competence: Know what you know and, more importantly, know where the boundaries of your competence lie",
            "Margin of Safety: Build buffers into timelines, finances, and software systems to absorb unexpected shocks"
        ]
    },
    {
        "category": "Sales & Negotiation",
        "title": "Chris Voss - Tactical Empathy and High-Stakes Negotiation",
        "query": "Chris Voss Never Split the Difference Mirroring Labeling Calibrated Questions",
        "key_concepts": [
            "Tactical Empathy: Acknowledge and articulate the other party's feelings and perspective before presenting your own argument",
            "Mirroring: Repeat the last 1 to 3 words the person spoke with an upward inflection to prompt deeper explanation without confrontation",
            "Labeling: Identify and name emotional states ('It seems like you're concerned about...') to neutralize negative emotions and amplify positive ones",
            "Calibrated Questions: Start questions with 'How' or 'What' ('How am I supposed to do that?') to hand problem-solving back to the counterpart",
            "The Accusation Audit: List every horrible thing the counterpart could think or say about you upfront to disarm their defense mechanisms"
        ]
    },
    {
        "category": "Agentic Architectures",
        "title": "Autonomous AI Agents - Memory Hierarchies and ReAct Loops",
        "query": "Autonomous Agent Architectures MemGPT ReAct Pattern Long Term Memory FTS5",
        "key_concepts": [
            "Hierarchical Memory: Working memory (context window), Episodic memory (recent logs), and Semantic memory (Obsidian / SQLite FTS5 vector store)",
            "The ReAct Loop: Thought (reasoning on state) -> Action (tool execution) -> Observation (parsing environment result) -> Next Thought",
            "Determinism vs Creativity: Route high-risk actions through deterministic guardrails; reserve LLM inference for judgment and synthesis",
            "Model Agnosticism: Decouple agent memory and knowledge bases from LLM weights; store distilled facts locally in portable Markdown/SQLite",
            "Self-Correction & Error Recovery: Log failed tool executions and feed error outputs back into subsequent reflection cycles"
        ]
    }
]


class ContinuousLearner:
    """Manages the background night-shift learning process."""

    def __init__(self, vault_path, data_path):
        self.vault_path = Path(vault_path)
        self.data_path = Path(data_path)
        self.lock = threading.Lock()
        self.worker = None
        self._stop_event = threading.Event()
        self.state_file = self.data_path / "learning_state.json"
        self._init_state()

    def _init_state(self):
        with self.lock:
            if not self.state_file.exists():
                initial = {
                    "running": False,
                    "started_at": None,
                    "completed_count": 0,
                    "current_topic": None,
                    "history": []
                }
                self.state_file.write_text(json.dumps(initial, indent=2), encoding="utf-8")

    def _read_state(self):
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except Exception:
            return {"running": False, "completed_count": 0, "current_topic": None, "history": []}

    def _save_state(self, state):
        try:
            self.state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")
        except Exception:
            pass

    def start(self):
        """Start the background learning worker thread."""
        with self.lock:
            if self.worker and self.worker.is_alive():
                return "Atlas Night Shift is already active and learning."
            self._stop_event.clear()
            state = self._read_state()
            state["running"] = True
            state["started_at"] = datetime.now().isoformat()
            self._save_state(state)

            self.worker = threading.Thread(target=self._run_loop, daemon=True, name="atlas-night-shift")
            self.worker.start()
            return "Atlas Night Shift started. Atlas is learning autonomously all night across creators, skills, and strategic frameworks."

    def stop(self):
        """Stop the background learning worker thread."""
        with self.lock:
            self._stop_event.set()
            state = self._read_state()
            state["running"] = False
            state["current_topic"] = None
            self._save_state(state)
            return "Atlas Night Shift stopped."

    def get_status(self):
        """Return current status of the continuous learner."""
        state = self._read_state()
        is_alive = bool(self.worker and self.worker.is_alive())
        return {
            "running": is_alive and state.get("running", False),
            "started_at": state.get("started_at"),
            "completed_count": state.get("completed_count", 0),
            "current_topic": state.get("current_topic"),
            "recent_history": state.get("history", [])[-5:]
        }

    def _log_to_memory(self, title, category, file_path):
        """Log completed learning session to Obsidian/Vault/Atlas/Atlas Memory/Learning Log.md."""
        try:
            if self.vault_path.name.lower() == "atlas":
                log_dir = self.vault_path / "Atlas Memory"
            else:
                log_dir = self.vault_path / "Atlas" / "Atlas Memory"
            log_dir.mkdir(parents=True, exist_ok=True)
            log_file = log_dir / "Learning Log.md"

            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            entry = f"- [{timestamp}] **Learned**: {title} (`{category}`) -> `Knowledge/{category}/{file_path.name}`\n"

            if not log_file.exists():
                initial_content = "# Atlas Autonomous Learning Log\n\nRecord of all autonomous knowledge sessions, frameworks, and creator studies.\n\n"
                log_file.write_text(initial_content + entry, encoding="utf-8")
            else:
                with open(log_file, "a", encoding="utf-8") as f:
                    f.write(entry)
        except Exception:
            pass

    def _run_loop(self):
        """Main background loop cycling through the curriculum."""
        while not self._stop_event.is_set():
            for item in CURRICULUM:
                if self._stop_event.is_set():
                    break

                title = item["title"]
                category = item["category"]
                query = item["query"]
                concepts = item["key_concepts"]

                # Update current topic in state
                state = self._read_state()
                state["current_topic"] = f"{title} ({category})"
                self._save_state(state)

                # Check if file exists already
                if self.vault_path.name.lower() == "atlas":
                    target_dir = self.vault_path / "Knowledge" / category
                else:
                    target_dir = self.vault_path / "Atlas" / "Knowledge" / category
                target_dir.mkdir(parents=True, exist_ok=True)
                safe_title = re.sub(r'[\\/*?:"<>|]', "_", title).strip()
                file_path = target_dir / f"{safe_title}.md"

                # If note does not exist or has minimal content, research and generate it
                if not file_path.exists() or file_path.stat().st_size < 400:
                    try:
                        # 1. Perform web search to gather live snippets and sources
                        results = web_research.search_duckduckgo(query, max_results=3)

                        # 2. Build structured Markdown note
                        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
                        lines = [
                            f"# {title}",
                            "",
                            f"- **Category**: {category}",
                            f"- **Distilled At**: {timestamp}",
                            f"- **Source Focus**: {query}",
                            "",
                            "## Core Philosophy & Key Insights"
                        ]
                        for c in concepts:
                            lines.append(f"- **{c.split(':')[0]}**:{c[len(c.split(':')[0]) + 1:] if ':' in c else ''}")

                        lines.append("")
                        lines.append("## Web Research & Citations")
                        for r in results:
                            lines.append(f"### [{r['title']}]({r['url']})")
                            if r.get("snippet"):
                                lines.append(f"> {r['snippet']}")
                            lines.append("")

                        lines.append("## Tactical Execution Checklist for Atlas")
                        lines.append("1. **Internalize**: Reference this framework whenever advising the user on related challenges.")
                        lines.append("2. **Context Injection**: Use BM25 search across Atlas memory to ground responses in these principles.")
                        lines.append("3. **Continuous Compounding**: Connect related topics to build an interconnected mental model network.")
                        lines.append("")
                        lines.append("## Tags")
                        tag_cat = category.lower().replace(" ", "-").replace("&", "and")
                        lines.append(f"#atlas-knowledge #{tag_cat} #high-leverage")

                        file_path.write_text("\n".join(lines), encoding="utf-8")

                        # 3. Refresh SQLite FTS5 index
                        try:
                            import server
                            server.refresh_vault(self.vault_path, server.VAULT_INDEX)
                        except Exception:
                            pass

                        # 4. Log to Atlas Memory
                        self._log_to_memory(title, category, file_path)

                        # 5. Update state
                        state = self._read_state()
                        state["completed_count"] = state.get("completed_count", 0) + 1
                        history = state.get("history", [])
                        history.append({
                            "title": title,
                            "category": category,
                            "time": datetime.now().isoformat(),
                            "path": str(file_path.name)
                        })
                        state["history"] = history
                        self._save_state(state)

                    except Exception as e:
                        # Log error and continue to next curriculum item
                        pass

                # Sleep between topics to maintain low CPU profile
                for _ in range(6):
                    if self._stop_event.is_set():
                        break
                    time.sleep(1)

            # Also run Night Shift research across active Atlas Missions
            try:
                from mission_engine import MissionEngine
                MissionEngine.instance(self.data_path, self.vault_path).run_night_shift()
            except Exception:
                pass

            # If completed curriculum, sleep 30 seconds before repeating or checking updates
            for _ in range(30):
                if self._stop_event.is_set():
                    break
                time.sleep(1)


# Global singleton instance
_LEARNER = None
_LEARNER_LOCK = threading.Lock()


def get_learner(vault_path=None, data_path=None):
    """Retrieve or initialize global ContinuousLearner singleton."""
    global _LEARNER
    with _LEARNER_LOCK:
        if _LEARNER is None:
            if vault_path is None or data_path is None:
                import server
                vault_path = server.VAULT
                data_path = server.DATA
            _LEARNER = ContinuousLearner(vault_path, data_path)
        return _LEARNER


def start_night_shift(vault_path=None, data_path=None):
    learner = get_learner(vault_path, data_path)
    return learner.start()


def stop_night_shift():
    learner = get_learner()
    return learner.stop()


def get_status():
    learner = get_learner()
    return learner.get_status()
