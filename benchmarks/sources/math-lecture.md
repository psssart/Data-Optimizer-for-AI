# Lecture 4: Convergence of Series

## 4.1 Definitions

Let $(a_n)_{n \ge 1}$ be a sequence of real numbers. The partial sums of the series $\sum_{n=1}^{\infty} a_n$ are

$$S_N = \sum_{n=1}^{N} a_n.$$

**Definition 4.1.** The series converges to $S$ if $S_N \to S$ as $N \to \infty$, that is, if for every $\varepsilon > 0$ there is an $N_0$ such that $|S_N - S| < \varepsilon$ for all $N \ge N_0$. Otherwise the series diverges.

**Definition 4.2.** The series converges absolutely if $\sum_{n=1}^{\infty} |a_n|$ converges.

## 4.2 A Necessary Condition

**Theorem 4.3.** If $\sum a_n$ converges, then $a_n \to 0$.

*Proof.* Since $a_n = S_n - S_{n-1}$ and both $S_n$ and $S_{n-1}$ tend to $S$, we get $a_n \to S - S = 0$.

The converse is false. The harmonic series is the standard counterexample: grouping its terms in blocks of length $2^k$ gives

$$\sum_{n=1}^{2^m} \frac{1}{n} \ge 1 + \frac{m}{2},$$

so its partial sums are unbounded although $1/n \to 0$.

## 4.3 Comparison Tests

**Theorem 4.4 (comparison).** Suppose $0 \le a_n \le b_n$ for all $n$. If $\sum b_n$ converges, so does $\sum a_n$. If $\sum a_n$ diverges, so does $\sum b_n$.

**Theorem 4.5 (ratio test).** Suppose $a_n > 0$ and

$$\lim_{n \to \infty} \frac{a_{n+1}}{a_n} = q.$$

If $q < 1$ the series converges; if $q > 1$ it diverges; if $q = 1$ the test gives no information.

**Example 4.6.** For $a_n = n^2 / 3^n$ we have

$$\frac{a_{n+1}}{a_n} = \frac{(n+1)^2}{3 n^2} \to \frac{1}{3} < 1,$$

so $\sum n^2 / 3^n$ converges.

## 4.4 The p-Series

**Theorem 4.7.** The series $\sum_{n=1}^{\infty} n^{-p}$ converges if and only if $p > 1$.

*Proof sketch.* For $p > 0$ the function $f(x) = x^{-p}$ is positive and decreasing, so the integral test applies:

$$\int_1^{\infty} x^{-p} \, dx = \lim_{t \to \infty} \frac{t^{1-p} - 1}{1 - p},$$

which is finite exactly when $p > 1$. For $p \le 0$ the terms do not tend to zero.

## Exercises

1. Decide whether $\sum_{n=1}^{\infty} \frac{n!}{n^n}$ converges.
2. Show that $\sum_{n=2}^{\infty} \frac{1}{n \ln n}$ diverges.
3. Find all real $x$ for which $\sum_{n=1}^{\infty} \frac{x^n}{n}$ converges.
