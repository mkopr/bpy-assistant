# Ingestion Throughput Benchmark Findings

**Timestamp**: 2026-06-27T07:11:09+00:00
**Node**: ROG
**Machine**: x86_64
**Python**: 3.13.14

## Configuration

| Parameter | Value |
|-----------|-------|
| chunk_count | 200 |
| model | nomic-embed-text |
| sequential concurrency | 1 |
| concurrent concurrency | 8 |

## Results

```
----------------------------------------------------------------------
stage         sequential_ms  concurrent_ms    speedup
----------------------------------------------------------------------
parse                    50             50       1.0x
embed                  7713           2737       2.8x
index                    98             97       1.0x
total                  7861           2884       2.7x
----------------------------------------------------------------------
bottleneck (sequential): embed
bottleneck (concurrent): embed
```

## Observations

Bottleneck (sequential): **embed**.
Bottleneck (concurrent): **embed**.
Embedding speedup: **2.8x** (concurrency 1 → 8).
Parse and index times remain stable across both runs.
