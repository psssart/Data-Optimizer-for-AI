# Collected Formulas

## Integrals

The Gaussian integral and one of its moments:

$$\int_{-\infty}^{\infty} e^{-a x^2} \, dx = \sqrt{\frac{\pi}{a}}, \qquad \int_{-\infty}^{\infty} x^2 e^{-a x^2} \, dx = \frac{1}{2a} \sqrt{\frac{\pi}{a}}.$$

A double integral over the unit disc in polar coordinates:

$$\iint_{x^2 + y^2 \le 1} (x^2 + y^2) \, dx \, dy = \int_0^{2\pi} \int_0^1 r^3 \, dr \, d\theta = \frac{\pi}{2}.$$

A contour integral by residues, for $|z_0| < 1$:

$$\oint_{|z| = 1} \frac{dz}{z - z_0} = 2\pi i.$$

## Sums and Products

$$\sum_{k=0}^{n} \binom{n}{k} x^k y^{n-k} = (x + y)^n$$

$$\prod_{p \text{ prime}} \frac{1}{1 - p^{-s}} = \sum_{n=1}^{\infty} \frac{1}{n^s}, \qquad \operatorname{Re} s > 1.$$

## Matrices

A rotation by the angle $\theta$ and its determinant:

$$R(\theta) = \begin{pmatrix} \cos\theta & -\sin\theta \\ \sin\theta & \cos\theta \end{pmatrix}, \qquad \det R(\theta) = 1.$$

A $3 \times 3$ system in matrix form:

$$\begin{bmatrix} 2 & -1 & 0 \\ -1 & 2 & -1 \\ 0 & -1 & 2 \end{bmatrix} \begin{bmatrix} x_1 \\ x_2 \\ x_3 \end{bmatrix} = \begin{bmatrix} 1 \\ 0 \\ 1 \end{bmatrix}$$

Its solution is $x_1 = x_2 = x_3 = 1$.

## Piecewise Definitions

$$|x| = \begin{cases} x & \text{if } x \ge 0, \\ -x & \text{if } x < 0. \end{cases}$$

$$H(t) = \begin{cases} 0, & t < 0, \\ \frac{1}{2}, & t = 0, \\ 1, & t > 0. \end{cases}$$

## A Derivation

Completing the square in a quadratic:

$$\begin{aligned} a x^2 + b x + c &= a \left( x^2 + \frac{b}{a} x \right) + c \\ &= a \left( x + \frac{b}{2a} \right)^2 - \frac{b^2}{4a} + c \\ &= a \left( x + \frac{b}{2a} \right)^2 - \frac{b^2 - 4ac}{4a}. \end{aligned}$$

Setting the last line to zero gives $x = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}$.

## Limits and Derivatives

$$\lim_{x \to 0} \frac{\sin x}{x} = 1, \qquad \frac{d}{dx} \left( x^x \right) = x^x (\ln x + 1).$$

The Taylor expansion of the exponential with its remainder:

$$e^x = \sum_{k=0}^{n} \frac{x^k}{k!} + \frac{e^{\xi}}{(n+1)!} x^{n+1}, \qquad \xi \in (0, x).$$
