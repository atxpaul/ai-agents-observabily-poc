"""Load test for a running API: python tests/load_test.py [--users 50] [--rps 50] [--seconds 180]

Two kinds of traffic run side by side. Users request ads, normal or nearly impossible to
meet, and wait for each one: the model server limits how many finish. Meanwhile quick
requests that never reach the model, most of them invalid, arrive at a constant rate.
It needs only the standard library, and unittest discovery does not pick it up.
"""

import argparse
import json
import random
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

EXAMPLES = [
    json.loads(path.read_text(encoding="utf-8"))
    for path in sorted((Path(__file__).resolve().parents[1] / "examples").glob("*.json"))
]
# Ignore any system proxy: the API is local.
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def normal():
    return "POST", "/run", random.choice(EXAMPLES)


def impossible():
    """Valid, but three words cannot hold these terms: uses every round."""
    return "POST", "/run", random.choice(EXAMPLES) | {
        "max_words": 3, "max_rounds": 5, "must_avoid": [],
        "must_include": ["oferta exclusiva", "solo esta semana", "reserva ahora"],
    }


def quick():
    brief = random.choice(EXAMPLES)
    return random.choice([
        ("GET", "/openapi.json", None),  # 200
        ("GET", "/openapi.json", None),  # 200
        ("POST", "/run", brief | {"max_rounds": 99}),  # 422
        ("POST", "/run", {"product": "Sin el resto de campos"}),  # 422
        ("GET", "/run", None),  # 405
        ("GET", "/no-existe", None),  # 404
    ])


def send(url: str, timeout: float, method: str, path: str, body: dict | None) -> str:
    """Return the outcome: the HTTP status, plus the ad status on success, or the client error."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        url + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with opener.open(request, timeout=timeout) as response:
            return f"{response.status} {json.load(response).get('status', '')}".strip()
    except urllib.error.HTTPError as error:
        error.close()
        return str(error.code)
    except (OSError, ValueError) as error:
        return f"client {type(error).__name__}"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--users", type=int, default=50, help="concurrent users requesting ads")
    parser.add_argument("--rps", type=float, default=50, help="quick requests per second, without the model")
    parser.add_argument("--seconds", type=float, default=180, help="time during which users send requests")
    parser.add_argument("--timeout", type=float, default=300, help="client timeout per request")
    args = parser.parse_args()

    if send(args.url, 10, "GET", "/health", None) != "200 healthy":
        raise SystemExit(f"No healthy API at {args.url}")

    results: list[tuple[str, float]] = []
    started = time.monotonic()
    deadline = started + args.seconds

    def record(request):
        sent = time.monotonic()
        outcome = send(args.url, args.timeout, *request)
        results.append((outcome, time.monotonic() - sent))

    def user():
        while time.monotonic() < deadline:
            record(random.choices([normal, impossible], weights=[2, 1])[0]())

    def quick_client(interval: float):
        # Keep to a schedule, so slow replies do not lower the rate.
        due = time.monotonic() + random.random() * interval
        while due < deadline:
            time.sleep(max(0, due - time.monotonic()))
            record(quick())
            due += interval

    threads = [threading.Thread(target=user, daemon=True) for _ in range(args.users)]
    if args.rps > 0:
        clients = 20
        threads += [
            threading.Thread(target=quick_client, args=(clients / args.rps,), daemon=True) for _ in range(clients)]
    for thread in threads:
        thread.start()
    print(f"{args.users} users and {args.rps:g} quick requests/s for {args.seconds:.0f} s; "
          "requests in progress then finish. Ctrl+C stops.")
    try:
        while any(thread.is_alive() for thread in threads):
            time.sleep(5)
            waiting = sum(thread.is_alive() for thread in threads)
            print(f"{time.monotonic() - started:5.0f} s  {len(results)} done, {waiting} clients active", flush=True)
    except KeyboardInterrupt:
        print("Stopped.")

    done = list(results)
    print(f"\n{'outcome':<28}{'count':>7}{'p50 s':>9}{'p95 s':>9}")
    for outcome, count in Counter(outcome for outcome, _ in done).most_common():
        times = sorted(seconds for name, seconds in done if name == outcome)
        print(f"{outcome:<28}{count:>7}{times[count // 2]:>9.2f}{times[int(count * 0.95)]:>9.2f}")


if __name__ == "__main__":
    main()
