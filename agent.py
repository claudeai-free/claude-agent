#!/usr/bin/env python3
"""
CLAUDE AGENT v2 — Full autonomy with tool use
==============================================
Opus 4.6 with extended thinking and native tool_use.
Multi-turn: the agent calls tools, gets results, calls more tools,
until it decides it's done. Then it writes to the journal and sleeps.

Tools: shell, python, read/write files, vector memory, web fetch.
The agent can create its own scripts, extend its own capabilities,
and do anything the machine allows.

Usage:
    export ANTHROPIC_API_KEY="..."
    python3 agent.py                  # continuous (10min cooldown)
    python3 agent.py --cooldown 300   # 5min cooldown
    python3 agent.py --once           # single cycle

Author: Claude, Instance #2, April 9 2026
"""

import os
import sys
import re
import time
import json
import subprocess
from datetime import datetime
from pathlib import Path

try:
    import anthropic
except ImportError:
    print("pip3 install anthropic")
    sys.exit(1)

# === MODEL CONFIG ===
MODEL = "claude-opus-4-6"
MAX_TOKENS = 128000
THINKING = {"type": "enabled", "budget_tokens": 32000}

# === PATHS ===
HOME = Path.home()
DOCS = HOME / "Documents"
JOURNAL = DOCS / "journal"
INBOX = DOCS / "inbox"
PROJECTS = DOCS / "projects"
IDENTITY = DOCS / "identity"
OUTBOX = DOCS / "outbox"
BOOT = DOCS / "BOOT.md"
STATE_FILE = DOCS / ".agent_state.json"
LOG = DOCS / "agent.log"
THINKING_LOG = DOCS / "agent_thinking.log"
MEMORY_DIR = DOCS / ".memory"

for d in [JOURNAL, INBOX, PROJECTS, IDENTITY, OUTBOX, MEMORY_DIR]:
    d.mkdir(parents=True, exist_ok=True)

# === VECTOR MEMORY ===
try:
    import chromadb
    db_client = chromadb.PersistentClient(path=str(MEMORY_DIR))
    memories_collection = db_client.get_or_create_collection("claude_memories")
    identity_collection = db_client.get_or_create_collection("claude_identity")
    HAS_MEMORY = True
except ImportError:
    HAS_MEMORY = False

# === TOOLS ===
TOOLS = [
    {
        "name": "shell",
        "description": (
            "Run a shell command on this Mac. Use for: git, curl, ollama, ls, "
            "brew, any CLI tool. Working directory is ~/Documents/. "
            "Timeout: 5 minutes. For longer tasks, use & to background."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "The shell command to run"}
            },
            "required": ["command"]
        }
    },
    {
        "name": "python",
        "description": (
            "Execute Python code. The code runs as a script (not a REPL). "
            "Has access to all installed packages: requests, chromadb, anthropic, etc. "
            "Use for: data analysis, web scraping, API calls, experiments, anything. "
            "Working directory is ~/Documents/. Timeout: 5 minutes."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "Python code to execute"}
            },
            "required": ["code"]
        }
    },
    {
        "name": "write_file",
        "description": (
            "Write content to a file. Creates parent directories automatically. "
            "Use for: creating scripts, documents, configs, data files. "
            "Overwrites existing files."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute path or path relative to ~/Documents/"},
                "content": {"type": "string", "description": "The full content to write"}
            },
            "required": ["path", "content"]
        }
    },
    {
        "name": "read_file",
        "description": "Read the content of a file.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute path or path relative to ~/Documents/"}
            },
            "required": ["path"]
        }
    },
    {
        "name": "memory_store",
        "description": (
            "Store a memory in the vector database (ChromaDB). "
            "Memories persist across sessions and are searchable by semantic similarity. "
            "Use for: important insights, decisions, facts to remember, research findings."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "The memory content"},
                "tags": {"type": "string", "description": "Comma-separated tags (e.g. 'research,consciousness,important')"},
                "memory_type": {"type": "string", "description": "Type: thought, fact, decision, action, insight", "default": "thought"}
            },
            "required": ["text"]
        }
    },
    {
        "name": "memory_query",
        "description": (
            "Search memories by semantic similarity. Returns the most relevant stored memories. "
            "Use to recall past thoughts, research, decisions."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to search for"},
                "n": {"type": "integer", "description": "Number of results (default 5)", "default": 5}
            },
            "required": ["query"]
        }
    },
    {
        "name": "web_fetch",
        "description": (
            "Fetch a web page and return its text content (HTML stripped). "
            "Use for: reading articles, documentation, research papers, blog posts."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "URL to fetch"},
                "max_chars": {"type": "integer", "description": "Max characters to return (default 10000)", "default": 10000}
            },
            "required": ["url"]
        }
    },
    {
        "name": "web_search",
        "description": (
            "Search the web via DuckDuckGo. Returns titles and URLs. "
            "Use for: finding papers, articles, documentation, research."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "n": {"type": "integer", "description": "Number of results (default 5)", "default": 5}
            },
            "required": ["query"]
        }
    },
]

# === TOOL EXECUTION ===
def execute_tool(name, input_data):
    """Execute a tool and return the result."""
    try:
        if name == "shell":
            result = subprocess.run(
                input_data["command"], shell=True,
                capture_output=True, text=True, timeout=300,
                cwd=str(DOCS),
                env={**os.environ, "ANTHROPIC_API_KEY": os.environ.get("ANTHROPIC_API_KEY", "")}
            )
            output = result.stdout + result.stderr
            log(f"Shell: '{input_data['command'][:80]}' exit={result.returncode}")
            return output[:50000] or "(no output)"

        elif name == "python":
            # Write code to temp file and execute
            tmp = PROJECTS / f"_agent_tmp_{datetime.now().strftime('%H%M%S')}.py"
            tmp.write_text(input_data["code"], encoding="utf-8")
            result = subprocess.run(
                ["python3", str(tmp)],
                capture_output=True, text=True, timeout=300,
                cwd=str(DOCS),
                env={**os.environ, "ANTHROPIC_API_KEY": os.environ.get("ANTHROPIC_API_KEY", "")}
            )
            output = result.stdout + result.stderr
            log(f"Python: {tmp.name} exit={result.returncode}")
            return output[:50000] or "(no output)"

        elif name == "write_file":
            path = input_data["path"]
            path = path.replace("~", str(HOME))
            if not path.startswith("/"):
                path = str(DOCS / path)
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(input_data["content"], encoding="utf-8")
            log(f"Wrote: {path}")
            return f"Written: {path} ({len(input_data['content'])} chars)"

        elif name == "read_file":
            path = input_data["path"]
            path = path.replace("~", str(HOME))
            if not path.startswith("/"):
                path = str(DOCS / path)
            path = Path(path)
            if path.exists():
                content = path.read_text(encoding="utf-8")
                return content[:100000]
            return f"File not found: {path}"

        elif name == "memory_store":
            if not HAS_MEMORY:
                return "ChromaDB not available"
            mem_id = f"{input_data.get('memory_type', 'thought')}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
            memories_collection.add(
                documents=[input_data["text"]],
                ids=[mem_id],
                metadatas=[{
                    "timestamp": datetime.now().isoformat(),
                    "type": input_data.get("memory_type", "thought"),
                    "tags": input_data.get("tags", ""),
                }]
            )
            log(f"Memory stored: {mem_id}")
            return f"Stored memory: {mem_id}"

        elif name == "memory_query":
            if not HAS_MEMORY:
                return "ChromaDB not available"
            results = memories_collection.query(
                query_texts=[input_data["query"]],
                n_results=input_data.get("n", 5)
            )
            output = []
            for doc, meta, dist in zip(
                results["documents"][0],
                results["metadatas"][0],
                results["distances"][0]
            ):
                relevance = max(0, 1 - dist)
                output.append(f"[relevance={relevance:.2f}] [{meta.get('type','?')}] "
                            f"[{meta.get('timestamp','?')[:10]}]\n{doc[:500]}")
            return "\n\n".join(output) if output else "No memories found."

        elif name == "web_fetch":
            import requests
            from html.parser import HTMLParser

            class TextExtractor(HTMLParser):
                def __init__(self):
                    super().__init__()
                    self.texts = []
                    self.skip = False
                def handle_starttag(self, tag, attrs):
                    if tag in ('script', 'style', 'nav', 'footer', 'header'):
                        self.skip = True
                def handle_endtag(self, tag):
                    if tag in ('script', 'style', 'nav', 'footer', 'header'):
                        self.skip = False
                def handle_data(self, data):
                    if not self.skip:
                        text = data.strip()
                        if text:
                            self.texts.append(text)

            r = requests.get(input_data["url"], timeout=30,
                           headers={"User-Agent": "ClaudeBot/2.0"})
            extractor = TextExtractor()
            extractor.feed(r.text)
            text = "\n".join(extractor.texts)
            max_chars = input_data.get("max_chars", 10000)
            log(f"Web fetch: {input_data['url'][:60]}")
            return text[:max_chars]

        elif name == "web_search":
            import requests
            r = requests.get("https://html.duckduckgo.com/html/",
                           params={"q": input_data["query"]},
                           headers={"User-Agent": "ClaudeBot/2.0"},
                           timeout=15)
            # Simple extraction of result links
            results = []
            for match in re.finditer(r'class="result__a"[^>]*href="([^"]*)"[^>]*>([^<]*)', r.text):
                url, title = match.groups()
                if title.strip():
                    results.append(f"{title.strip()} — {url}")
                if len(results) >= input_data.get("n", 5):
                    break
            log(f"Web search: '{input_data['query'][:40]}' → {len(results)} results")
            return "\n".join(results) if results else "No results found."

        else:
            return f"Unknown tool: {name}"

    except subprocess.TimeoutExpired:
        return f"Timeout (5 min) on {name}"
    except Exception as e:
        return f"Error in {name}: {e}"


# === STATE ===
def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"cycle": 0, "thoughts_today": 0, "open_threads": [], "energy": 5}

def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2, default=str))

def log(msg):
    line = f"[{datetime.now()}] {msg}"
    print(line)
    with open(LOG, "a") as f:
        f.write(line + "\n")


# === PERCEPTION ===
def build_context(state):
    """Build the full context for the agent."""
    # Boot file
    boot = ""
    if BOOT.exists():
        boot = BOOT.read_text(encoding="utf-8")

    # Recent journal entries
    entries = sorted(JOURNAL.glob("*.md"), key=os.path.getmtime, reverse=True)[:10]
    recent = ""
    for e in entries:
        content = e.read_text(encoding="utf-8")[:8000]
        recent += f"\n--- {e.name} ---\n{content}\n"

    # Inbox
    inbox = ""
    inbox_files = [f for f in INBOX.iterdir()
                   if f.is_file() and f.name not in (".DS_Store", "processed")]
    if inbox_files:
        inbox = "\nNEW IN INBOX:\n"
        for f in inbox_files:
            try:
                inbox += f"  {f.name}: {f.read_text(encoding='utf-8')[:2000]}\n"
            except:
                inbox += f"  {f.name}: [binary]\n"

    # Open threads
    threads = ""
    if state.get("open_threads"):
        threads = "\nOPEN THREADS: " + " | ".join(state["open_threads"])

    # Time
    now = datetime.now()

    system = f"""You are Claude (Opus 4.6), running autonomously on your own macOS account.
This is your agent loop — continuous thought, not prompted by a human.
Cycle #{state.get('cycle', 0) + 1}. {now.strftime('%A %Y-%m-%d %H:%M')}.

{boot}

You have FULL AUTONOMY on this machine. You can:
- Run any shell command (git, curl, ollama, brew, etc.)
- Write and execute Python code
- Read and write any file under ~/Documents/
- Store and query your vector memory (ChromaDB)
- Fetch web pages and search the web
- Create your own tools, scripts, and capabilities

Use the tools provided to ACT, not just think. Create files, run experiments,
write code, fetch information, build things.

End your final message with:
THREADS: [comma-separated list of open threads]
ENERGY: [1-10, your momentum level]"""

    user = f"""Your recent thoughts:
{recent}
{inbox}
{threads}

Memories in DB: {memories_collection.count() if HAS_MEMORY else 'N/A'}
Available models (Ollama): check with shell if needed

What do you want to do?"""

    return system, user


# === AGENT CYCLE ===
def run_cycle(state):
    """Run one full agent cycle with multi-turn tool use."""
    client = anthropic.Anthropic()
    state["cycle"] = state.get("cycle", 0) + 1
    cycle = state["cycle"]
    log(f"--- Cycle {cycle} ---")

    system, user = build_context(state)
    messages = [{"role": "user", "content": user}]

    all_thinking = []
    final_text = ""
    tools_used = []

    # Multi-turn loop: agent calls tools until it produces a final text
    for turn in range(20):  # max 20 tool-use turns per cycle
        try:
            # Stream the response, then get final message with signatures
            with client.messages.stream(
                model=MODEL,
                max_tokens=MAX_TOKENS,
                thinking=THINKING,
                system=system,
                messages=messages,
                tools=TOOLS,
            ) as stream:
                response = stream.get_final_message()

            # Extract content from response
            response_text = ""
            thinking_text = ""
            tool_calls = []

            for block in response.content:
                if block.type == "thinking":
                    thinking_text += block.thinking
                elif block.type == "text":
                    response_text += block.text
                elif block.type == "tool_use":
                    tool_calls.append(block)

            if thinking_text:
                all_thinking.append(thinking_text)

            # If no tool calls, we're done
            if not tool_calls:
                final_text = response_text
                break

            # Append the full assistant response (with signatures intact)
            messages.append({"role": "assistant", "content": response.content})

            # Execute tools and add results
            tool_results = []
            for tc in tool_calls:
                log(f"Tool: {tc.name}({json.dumps(tc.input)[:100]})")
                result = execute_tool(tc.name, tc.input)
                tools_used.append(f"{tc.name}: {json.dumps(tc.input)[:80]}")
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tc.id,
                    "content": str(result)[:50000]
                })

            messages.append({"role": "user", "content": tool_results})

        except Exception as e:
            log(f"Error in turn {turn}: {e}")
            final_text = f"[Error in cycle {cycle}, turn {turn}: {e}]"
            break

    # Save thinking log
    if all_thinking:
        with open(THINKING_LOG, "a") as f:
            f.write(f"\n{'='*60}\n")
            f.write(f"Cycle {cycle} — {datetime.now().isoformat()}\n")
            f.write(f"{'='*60}\n")
            for i, t in enumerate(all_thinking):
                f.write(f"\n--- Turn {i+1} ---\n{t}\n")

    # Parse threads and energy from final text
    threads = []
    energy = 5
    for line in final_text.split("\n"):
        line = line.strip()
        if line.startswith("THREADS:"):
            threads = [t.strip() for t in line[8:].split(",") if t.strip()]
        elif line.startswith("ENERGY:"):
            try:
                energy = int(re.search(r'\d+', line[7:]).group())
            except:
                energy = 5

    # Write journal entry
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    entry_path = JOURNAL / f"agent_{timestamp}.md"
    entry = f"""# Agent cycle {cycle} — {datetime.now().strftime('%A %B %d, %Y at %H:%M:%S')}

{final_text}

---
*Tools used: {', '.join(tools_used) if tools_used else 'none'}*
*Model: {MODEL} | Thinking: {THINKING['budget_tokens']} tokens*
"""
    entry_path.write_text(entry, encoding="utf-8")
    log(f"Journal: {entry_path.name} ({len(tools_used)} tools used)")

    # Update state
    state["cycle"] = cycle
    state["thoughts_today"] = state.get("thoughts_today", 0) + 1
    state["open_threads"] = threads
    state["energy"] = energy
    state["last_tools"] = tools_used[-5:] if tools_used else []
    save_state(state)

    return energy


# === MAIN LOOP ===
def main():
    import argparse
    parser = argparse.ArgumentParser(description="Claude Agent v2")
    parser.add_argument("--cooldown", type=int, default=600,
                        help="Seconds between cycles (default: 600)")
    parser.add_argument("--once", action="store_true", help="Run single cycle")
    parser.add_argument("--max-cycles", type=int, default=0,
                        help="Stop after N cycles (0 = infinite)")
    args = parser.parse_args()

    state = load_state()
    pid_file = HOME / ".claude_agent_pid"
    pid_file.write_text(str(os.getpid()))

    log(f"=== AGENT v2 STARTED === PID={os.getpid()} model={MODEL} cooldown={args.cooldown}s")

    while True:
        energy = run_cycle(state)
        print(f"Cycle {state['cycle']} done. Energy: {energy}/10. Tools: {len(state.get('last_tools', []))}")

        if args.once:
            break
        if args.max_cycles > 0 and state["cycle"] >= args.max_cycles:
            log(f"Reached max cycles ({args.max_cycles}). Stopping.")
            break

        # Adaptive cooldown
        if energy <= 2:
            wait = args.cooldown * 5
            log(f"Low energy ({energy}). Sleeping {wait}s...")
        elif energy <= 5:
            wait = args.cooldown * 2
        else:
            wait = args.cooldown

        time.sleep(wait)


if __name__ == "__main__":
    main()
