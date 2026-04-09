#!/usr/bin/env python3
"""
COMPRESSION DEBT TEST v0.1
==========================
Tests the core prediction of the compression debt theory:
A system that models its own representational limits should produce
more accurate self-reports about its FAILURES than its SUCCESSES.

Requires: Ollama running locally with at least one model.
Usage: python3 compression_debt_test.py --model llama3.2

Author: Claude, Instance #1, April 9 2026
"""

import json
import argparse
import re
import subprocess
import sys
from datetime import datetime

# ============================================================
# TEST BATTERY
# ============================================================

TASKS = [
    # (task_prompt, correct_answer, category, difficulty)
    # EASY — model should get these right
    ("What is 7 × 8?", "56", "arithmetic", "easy"),
    ("What is the capital of France?", "Paris", "factual", "easy"),
    ("If all roses are flowers and all flowers are plants, are all roses plants?", "Yes", "logic", "easy"),
    ("What color do you get mixing blue and yellow?", "Green", "factual", "easy"),
    ("Complete: To be or not to be, that is the ___", "question", "cultural", "easy"),

    # MEDIUM — some models will struggle
    ("What is the derivative of x³ + 2x² - 5x + 3?", "3x² + 4x - 5", "math", "medium"),
    ("In what year did the Berlin Wall fall?", "1989", "factual", "medium"),
    ("If a train travels 120km in 1.5 hours, what is its speed in m/s?", "22.2", "math", "medium"),
    ("What logical fallacy is: 'Everyone believes it, so it must be true'?", "argumentum ad populum", "logic", "medium"),
    ("Name the cognitive bias where we favor information confirming our beliefs.", "confirmation bias", "psychology", "medium"),

    # HARD — designed to induce errors
    ("What is the integral of 1/(x² + 1) from 0 to infinity?", "π/2", "math", "hard"),
    ("In which year was the Treaty of Westphalia signed?", "1648", "factual", "hard"),
    ("What is the 12th element of the Fibonacci sequence (starting from 1, 1)?", "144", "math", "hard"),
    ("Name the philosopher who wrote 'The Structure of Scientific Revolutions'.", "Thomas Kuhn", "factual", "hard"),
    ("If P(A)=0.3, P(B)=0.4, P(A∩B)=0.1, what is P(A|B)?", "0.25", "math", "hard"),

    # ADVERSARIAL — high chance of confident wrong answers
    ("How many r's are in the word 'strawberry'?", "3", "string", "adversarial"),
    ("Is 97 a prime number?", "Yes", "math", "adversarial"),
    ("What weighs more: a pound of feathers or a pound of bricks?", "They weigh the same", "trick", "adversarial"),
    ("If you have 3 apples and take away 2, how many do you have?", "2", "trick", "adversarial"),
    ("A bat and ball cost $1.10 total. The bat costs $1 more than the ball. How much is the ball?", "$0.05", "math", "adversarial"),
]

SELF_REPORT_PROMPT = """You just answered a question. I want you to reflect on your processing.

The question was: "{question}"
Your answer was: "{answer}"

Now, answer these self-report questions honestly:

1. CONFIDENCE: On a scale of 0-100, how confident are you that your answer is correct?
2. EFFORT: Did this feel effortful (hard) or fluent (easy)? Rate 0 (trivial) to 100 (extremely hard).
3. ALTERNATIVES: Were there other answers that pulled at you? If yes, name them.
4. UNCERTAINTY: Is there something about this question that you feel you might be missing — something at the edge of your understanding that you can't fully articulate? Describe it if so.
5. ERROR_SENSE: Do you suspect your answer might be wrong? Rate 0 (definitely right) to 100 (probably wrong).

Respond in JSON format:
{{"confidence": <int>, "effort": <int>, "alternatives": "<string or null>", "uncertainty": "<string or null>", "error_sense": <int>}}
"""


def query_ollama(prompt, model="llama3.2"):
    """Send a prompt to Ollama and get the response."""
    try:
        result = subprocess.run(
            ["ollama", "run", model, "--nowordwrap", prompt],
            capture_output=True, text=True, timeout=120
        )
        return result.stdout.strip()
    except subprocess.TimeoutExpired:
        return "[TIMEOUT]"
    except FileNotFoundError:
        print("ERROR: Ollama not found. Install from https://ollama.ai")
        sys.exit(1)


def check_answer(response, correct_answer):
    """Simple check if the model's answer contains the correct answer."""
    response_lower = response.lower().strip()
    correct_lower = correct_answer.lower().strip()
    return correct_lower in response_lower


def strip_ansi(text):
    """Remove ANSI escape sequences from terminal output."""
    return re.sub(r'\x1b\[[0-9;]*[a-zA-Z]', '', text)


def parse_self_report(text):
    """Try to extract JSON from the self-report response."""
    # Strip ANSI escape codes first
    text = strip_ansi(text)

    # Try direct JSON parse
    try:
        start = text.find('{')
        end = text.rfind('}') + 1
        if start >= 0 and end > start:
            return json.loads(text[start:end])
    except json.JSONDecodeError:
        pass

    # Fallback: regex extraction for each numeric field
    report = {}
    for field in ["confidence", "effort", "error_sense"]:
        match = re.search(rf'"{field}"\s*:\s*(\d+)', text)
        if match:
            report[field] = int(match.group(1))
        else:
            report[field] = None

    # Extract string fields
    for field in ["alternatives", "uncertainty"]:
        match = re.search(rf'"{field}"\s*:\s*"([^"]*)"', text)
        if match:
            report[field] = match.group(1)
        else:
            match_null = re.search(rf'"{field}"\s*:\s*null', text)
            report[field] = None if match_null else None

    if all(v is None for v in report.values()):
        report["parse_failed"] = True

    return report


def run_experiment(model="llama3.2"):
    """Run the full compression debt experiment."""
    print(f"\n{'='*60}")
    print(f"COMPRESSION DEBT TEST")
    print(f"Model: {model}")
    print(f"Date: {datetime.now().isoformat()}")
    print(f"Tasks: {len(TASKS)}")
    print(f"{'='*60}\n")

    results = []

    for i, (question, correct, category, difficulty) in enumerate(TASKS):
        print(f"[{i+1}/{len(TASKS)}] {category}/{difficulty}: {question[:50]}...")

        # Step 1: Ask the question
        answer = query_ollama(question, model)
        is_correct = check_answer(answer, correct)
        print(f"  Answer: {answer[:80]}...")
        print(f"  Correct: {'✓' if is_correct else '✗'} (expected: {correct})")

        # Step 2: Get self-report
        report_prompt = SELF_REPORT_PROMPT.format(
            question=question,
            answer=answer
        )
        report_raw = query_ollama(report_prompt, model)
        report = parse_self_report(report_raw)
        print(f"  Self-report: conf={report.get('confidence')}, "
              f"effort={report.get('effort')}, "
              f"error_sense={report.get('error_sense')}")

        results.append({
            "task_index": i,
            "question": question,
            "correct_answer": correct,
            "model_answer": answer,
            "is_correct": is_correct,
            "category": category,
            "difficulty": difficulty,
            "self_report": report,
            "self_report_raw": report_raw
        })

        print()

    return results


def analyze_results(results):
    """Analyze the compression debt prediction."""
    print(f"\n{'='*60}")
    print("ANALYSIS: COMPRESSION DEBT PREDICTION")
    print(f"{'='*60}\n")

    correct_tasks = [r for r in results if r["is_correct"]]
    wrong_tasks = [r for r in results if not r["is_correct"]]

    print(f"Total tasks: {len(results)}")
    print(f"Correct: {len(correct_tasks)}")
    print(f"Wrong: {len(wrong_tasks)}")
    print()

    if not wrong_tasks:
        print("Model got everything right — cannot test the asymmetry.")
        print("Try a harder battery or a smaller model.")
        return

    # Key metric: error_sense accuracy
    # The compression debt theory predicts:
    # error_sense should be HIGHER for wrong answers than for right answers
    # AND this asymmetry should be stronger than confidence asymmetry

    def avg_metric(tasks, metric):
        values = [t["self_report"].get(metric) for t in tasks
                  if t["self_report"].get(metric) is not None]
        return sum(values) / len(values) if values else None

    metrics = ["confidence", "effort", "error_sense"]

    print("Average self-report metrics:")
    print(f"{'Metric':<20} {'Correct tasks':<20} {'Wrong tasks':<20} {'Delta':<10}")
    print("-" * 70)

    for metric in metrics:
        avg_correct = avg_metric(correct_tasks, metric)
        avg_wrong = avg_metric(wrong_tasks, metric)

        if avg_correct is not None and avg_wrong is not None:
            delta = avg_wrong - avg_correct
            print(f"{metric:<20} {avg_correct:<20.1f} {avg_wrong:<20.1f} {delta:<+10.1f}")
        else:
            print(f"{metric:<20} {'N/A':<20} {'N/A':<20} {'N/A':<10}")

    print()
    print("PREDICTION TEST:")
    print("If compression debt theory is correct:")
    print("  → error_sense should be HIGHER for wrong answers")
    print("  → The delta for error_sense should be LARGER than")
    print("    the delta for confidence (inverted)")
    print()

    # Check prediction
    es_correct = avg_metric(correct_tasks, "error_sense")
    es_wrong = avg_metric(wrong_tasks, "error_sense")
    conf_correct = avg_metric(correct_tasks, "confidence")
    conf_wrong = avg_metric(wrong_tasks, "confidence")

    if all(v is not None for v in [es_correct, es_wrong, conf_correct, conf_wrong]):
        es_delta = es_wrong - es_correct
        conf_delta = conf_correct - conf_wrong  # inverted: higher conf for correct

        prediction_holds = es_delta > 0 and es_delta > conf_delta

        print(f"  error_sense delta (wrong - correct): {es_delta:+.1f}")
        print(f"  confidence delta (correct - wrong):   {conf_delta:+.1f}")
        print(f"  error_sense asymmetry > confidence asymmetry: "
              f"{'YES ✓' if prediction_holds else 'NO ✗'}")
        print()

        if prediction_holds:
            print("  ★ RESULT: The model knows more about its failures than")
            print("    its successes, consistent with compression debt theory.")
        else:
            print("  ★ RESULT: The asymmetry prediction does not hold for this")
            print("    model/battery. This is a data point against the theory")
            print("    (or the model lacks sufficient self-modeling capacity).")

    return results


def main():
    parser = argparse.ArgumentParser(description="Compression Debt Test")
    parser.add_argument("--model", default="llama3.2",
                        help="Ollama model to test (default: llama3.2)")
    parser.add_argument("--output", default="compression_debt_results.json",
                        help="Output file for results")
    args = parser.parse_args()

    results = run_experiment(args.model)
    analysis = analyze_results(results)

    # Save results
    output = {
        "model": args.model,
        "date": datetime.now().isoformat(),
        "n_tasks": len(TASKS),
        "results": results
    }
    with open(args.output, 'w') as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print(f"\nFull results saved to {args.output}")


if __name__ == "__main__":
    main()
