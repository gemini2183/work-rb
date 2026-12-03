# интервалы Вильсона для долей (k/n)
from math import sqrt
def wil(k,n,z=1.96):
    if not n: return (0,0)
    p=k/n; d=1+z*z/n; c=p+z*z/(2*n); h=z*sqrt(p*(1-p)/n+z*z/(4*n*n))
    return (max(0,(c-h)/d), (c+h)/d)
def fm(k,n):
    lo,hi=wil(k,n)
    return f"{100*k/n:.2f}% ({int(k)}/{int(n)}) [{100*lo:.2f}–{100*hi:.2f}]" if n else "—"
