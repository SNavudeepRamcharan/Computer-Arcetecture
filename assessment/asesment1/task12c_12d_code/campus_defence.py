"""Task 12D - deterministic traffic, timed loops and archive index tests."""
from bisect import bisect_left
from random import Random
from statistics import median
from time import perf_counter_ns
from campus_redesign import readings, evaluate, THRESHOLD

def central(values):
    return sum(v >= THRESHOLD for v in values), 64 * len(values)

def individual(values):
    alerts = sum(v >= THRESHOLD for v in values)
    return alerts, 64 * (alerts + 10)

def timing(fn, values, repeats=5):
    fn(values)  # warm-up
    samples = []
    for _ in range(repeats):
        start = perf_counter_ns()
        fn(values)
        samples.append((perf_counter_ns() - start) / 1e6)
    return median(samples)

def traffic_bench():
    print("READINGS/s | HOT% | ALERTS | A Mbps | B Mbps | B+ Mbps")
    for n, hot in [(1000, 5), (20000, 50), (20000, 100)]:
        x = readings(n, hot)
        alerts, a, b, g = evaluate(x)
        assert central(x) == (alerts, a)
        assert individual(x) == (alerts, b)
        print(f"{n:10} | {hot:4} | {alerts:6} | "
              f"{a*8/1e6:6.5f} | {b*8/1e6:7.5f} | {g*8/1e6:8.5f}")
        print("  Median ms / A, B, B+ (incl. validation): "
              + ", ".join(f"{timing(fn, x):.4f}"
                          for fn in (central, individual, evaluate)))

def index_bench():
    rng = Random(192524228)
    keys = list(range(20000))
    rng.shuffle(keys)
    queries = [rng.randrange(len(keys)) for _ in range(100)]
    def experiment():
        t0 = perf_counter_ns()
        ordered = sorted(keys)
        t1 = perf_counter_ns()
        scan = [keys[keys.index(k)] for k in queries]
        t2 = perf_counter_ns()
        indexed = [ordered[bisect_left(ordered, k)] for k in queries]
        t3 = perf_counter_ns()
        assert scan == indexed == queries
        return [(t1-t0)/1e6, (t2-t1)/1e6, (t3-t2)/1e6]
    experiment()
    s, l, b = map(median, zip(*(experiment() for _ in range(5))))
    print(f"Index: {len(keys)} keys, {len(queries)} successful searches")
    print(f"Median: sort={s:.4f} ms, scan100={l:.4f} ms, "
          f"binary100={b:.4f} ms")
    if l > b:
        print(f"Estimated break-even queries/day: {100*s/(l-b):.2f}")
        for q in (10, 10000):
            print(f"{q:5} queries/day: scan={q*l/100:.4f} ms, "
                  f"index+sort={s+q*b/100:.4f} ms")
    print("PASS: identical lookup results")

if __name__ == "__main__":
    import platform
    print("Python", platform.python_version(), "|", platform.machine(),
          "|", platform.system())
    traffic_bench()
    index_bench()
