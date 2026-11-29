"""Boundaries where two methods put the cut in different pauses."""
import sys, numpy as np
from compare import energy_db, silences, load
name, a, b = sys.argv[1:4]
P = silences(energy_db(name)); S = np.array([p[0] for p in P]); E = np.array([p[1] for p in P])
def pause_of(t):
    k = np.searchsorted(S, t) - 1
    return k if k >= 0 and S[k] <= t <= E[k] else None
A, B = load(name, a)["sentences"], load(name, b)["sentences"]
same = diff = 0
for i in range(len(A) - 1):
    ma = (A[i]["end"] + A[i+1]["start"]) / 2 if A[i]["end"] and A[i+1]["start"] else None
    mb = (B[i]["end"] + B[i+1]["start"]) / 2
    pa, pb = (pause_of(ma) if ma else None), pause_of(mb)
    if pa is not None and pa == pb: same += 1; continue
    diff += 1
    print(f"#{i}->{i+1}  {a}: {ma and round(ma,2)} pause={pa}   {b}: {round(mb,2)} pause={pb}")
    print(f"    ...{A[i]['text'][-50:]!r} | {A[i+1]['text'][:40]!r}")
print(f"same pause: {same}, different/none: {diff}")
