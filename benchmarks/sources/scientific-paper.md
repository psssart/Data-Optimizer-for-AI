# Heat Transport in Layered Sandstone: a Simple Two-Layer Model

## Abstract

We model steady heat conduction through a slab made of two sandstone layers with different conductivities. A closed-form expression for the effective conductivity is derived and compared with 14 laboratory samples. The model reproduces the measured values with a mean relative error of 3.8%, and the remaining differences are explained by contact resistance at the interface.

## 1. Introduction

Layered sedimentary rock conducts heat differently along and across its bedding. For geothermal design the cross-bedding value matters most, because heat flows vertically from depth. Measurements on whole cores are slow, so a model that predicts the effective conductivity from the properties of individual layers is useful in practice.

## 2. Model

Consider a slab of thickness $L = L_1 + L_2$ with conductivities $k_1$ and $k_2$. In steady state the heat flux $q$ is the same in both layers, and Fourier's law gives

$$q = -k_i \frac{dT}{dx}, \qquad i = 1, 2.$$

Integrating across each layer and adding the temperature drops yields the series formula

$$k_{\mathrm{eff}} = \frac{L_1 + L_2}{L_1 / k_1 + L_2 / k_2}.$$

With a contact resistance $R_c$ at the interface the denominator gains one term:

$$k_{\mathrm{eff}} = \frac{L}{L_1 / k_1 + L_2 / k_2 + R_c}.$$

For thin layers, where $L_1 \ll L_2$, the first term may be neglected only if $k_1$ is not much smaller than $k_2$; otherwise the thin layer controls the flux.

## 3. Samples and Method

Fourteen cores were cut from two quarries. Each core was 50 mm in diameter and between 30 and 60 mm long. Conductivity was measured with a guarded hot plate at a mean temperature of 25 C, and each value is the average of three runs.

## 4. Results

The table compares the measured and predicted conductivities for four representative samples.

| Sample | $L_1/L$ | Measured | Predicted |
|:--|--:|--:|--:|
| A-03 | 0.21 | 2.41 | 2.47 |
| A-07 | 0.48 | 2.02 | 2.09 |
| B-02 | 0.35 | 1.76 | 1.84 |
| B-11 | 0.62 | 1.55 | 1.61 |

Conductivities are in W/(m K). The model overestimates every sample, by 0.06 W/(m K) on average. Fitting $R_c$ to all 14 samples gives $R_c = 1.9 \times 10^{-3}$ m$^2$K/W, after which the mean error falls from 3.8% to 1.2%.

## 5. Conclusion

A series model with a single interface resistance describes cross-bedding conduction in two-layer sandstone well. The fitted resistance is small but not negligible, and it should be measured rather than assumed when layers are thin.

## References

1. Carslaw, H. S. and Jaeger, J. C. Conduction of Heat in Solids. Second edition, 1959.
2. Clauser, C. and Huenges, E. Thermal conductivity of rocks and minerals. Rock Physics and Phase Relations, 1995.
3. Somerton, W. H. Thermal Properties and Temperature-Related Behavior of Rock/Fluid Systems, 1992.
