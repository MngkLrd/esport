"""Uncalibrated CS2 benchmark, not a production prediction model."""
from functools import lru_cache
from math import comb

def mr12(a,b,q):
    if not (type(a) is int and type(b) is int and type(q) in (int,float) and 0<=q<=1 and 0<=a<=13 and 0<=b<=13 and (a,b)!=(13,13)): raise ValueError('invalid state')
    tie=comb(6,3)*q**3*(1-q)**3
    ot=sum(comb(6,k)*q**k*(1-q)**(6-k) for k in range(4,7))/(1-tie)
    @lru_cache(None)
    def p(i,j):
        if i==13: return 1.
        if j==13: return 0.
        if i==12 and j==12: return ot
        return q*p(i+1,j)+(1-q)*p(i,j+1)
    return p(a,b)
