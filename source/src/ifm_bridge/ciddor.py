"""Ciddor (1996) air refractive index and wavelength compensation for HeNe lasers."""

from __future__ import annotations

import math

# Standard HeNe vacuum wavelength in nm and ambient CO2 assumption in ppm.
HENE_WAVELENGTH_NM = 632.991354
DEFAULT_CO2_PPM = 450.0

# Saturation vapor pressure of water (Ciddor 1996, Appendix A)
_SVP_A = 1.2378847e-5
_SVP_B = -1.9121316e-2
_SVP_C = 33.93711047
_SVP_D = -6.3431645e3

# Enhancement factor f(p, t)
_EF_ALPHA = 1.00062
_EF_BETA = 3.14e-8
_EF_GAMMA = 5.6e-7

# Compressibility Z(T, p, x_w)
_Z_A0 = 1.58123e-6
_Z_A1 = -2.9331e-8
_Z_A2 = 1.1043e-10
_Z_B0 = 5.707e-6
_Z_B1 = -2.051e-8
_Z_C0 = 1.9898e-4
_Z_C1 = -2.376e-6
_Z_D = 1.83e-11
_Z_E = -0.765e-8

# Dry air & water vapor dispersion coefficients
_K0 = 238.0185
_K1 = 5792105.0
_K2 = 57.362
_K3 = 167917.0

_W_CF = 1.022
_W_0 = 295.235
_W_1 = 2.6422
_W_2 = -0.032380
_W_3 = 0.004028

_GAS_R = 8.314510
_MOLAR_MASS_H2O = 0.018015


def _compressibility(temp_k: float, pressure_pa: float, x_w: float) -> float:
    """Compute compressibility factor Z for moist air per Ciddor (1996)."""
    temp_c = temp_k - 273.15
    p_ratio = pressure_pa / temp_k
    return (
        1.0
        - p_ratio
        * (
            _Z_A0
            + _Z_A1 * temp_c
            + _Z_A2 * temp_c * temp_c
            + (_Z_B0 + _Z_B1 * temp_c) * x_w
            + (_Z_C0 + _Z_C1 * temp_c) * x_w * x_w
        )
        + p_ratio * p_ratio * (_Z_D + _Z_E * x_w * x_w)
    )


def compute_refractive_index(
    temp_c: float,
    pressure_hpa: float,
    rh_pct: float,
    co2_ppm: float = DEFAULT_CO2_PPM,
    wavelength_nm: float = HENE_WAVELENGTH_NM,
) -> float:
    """Compute phase refractive index n_air using Ciddor (1996) equations.

    Args:
        temp_c: Air temperature in degrees Celsius (must be > -273.15).
        pressure_hpa: Barometric air pressure in hPa / mbar (must be > 0).
        rh_pct: Relative humidity in percent [0.0, 100.0].
        co2_ppm: CO2 mole fraction in ppm (default 450.0 ppm).
        wavelength_nm: Vacuum laser wavelength in nm (default HeNe 632.991354 nm).

    Returns:
        Phase refractive index of air (dimensionless, near 1.00027 at STP).
    """
    if temp_c <= -273.15 or not math.isfinite(temp_c):
        raise ValueError(f"Invalid temperature in deg C: {temp_c}")
    if pressure_hpa <= 0.0 or not math.isfinite(pressure_hpa):
        raise ValueError(f"Invalid pressure in hPa: {pressure_hpa}")
    if rh_pct < 0.0 or rh_pct > 100.0 or not math.isfinite(rh_pct):
        raise ValueError(f"Invalid relative humidity in %: {rh_pct}")
    if co2_ppm < 0.0 or not math.isfinite(co2_ppm):
        raise ValueError(f"Invalid CO2 concentration in ppm: {co2_ppm}")
    if wavelength_nm <= 0.0 or not math.isfinite(wavelength_nm):
        raise ValueError(f"Invalid wavelength in nm: {wavelength_nm}")

    temp_k = temp_c + 273.15
    pressure_pa = pressure_hpa * 100.0
    sigma = 1000.0 / wavelength_nm
    sigma2 = sigma * sigma

    p_sv = math.exp(_SVP_A * temp_k * temp_k + _SVP_B * temp_k + _SVP_C + _SVP_D / temp_k)
    enh = _EF_ALPHA + _EF_BETA * pressure_pa + _EF_GAMMA * temp_c * temp_c
    x_w = enh * (rh_pct / 100.0) * p_sv / pressure_pa

    n_as_minus_1 = (_K1 / (_K0 - sigma2) + _K3 / (_K2 - sigma2)) * 1e-8
    n_axs_minus_1 = n_as_minus_1 * (1.0 + 0.534e-6 * (co2_ppm - 450.0))

    n_ws_minus_1 = (
        _W_CF
        * (_W_0 + _W_1 * sigma2 + _W_2 * sigma2 * sigma2 + _W_3 * sigma2 * sigma2 * sigma2)
        * 1e-8
    )

    molar_mass_dry = 1e-3 * (28.9635 + 12.011e-6 * (co2_ppm - 400.0))

    z_axs = _compressibility(288.15, 101325.0, 0.0)
    rho_axs = (101325.0 * molar_mass_dry) / (z_axs * _GAS_R * 288.15)

    z_ws = _compressibility(293.15, 1333.0, 1.0)
    rho_ws = (1333.0 * _MOLAR_MASS_H2O) / (z_ws * _GAS_R * 293.15)

    z_air = _compressibility(temp_k, pressure_pa, x_w)
    rho_a = (pressure_pa * molar_mass_dry / (z_air * _GAS_R * temp_k)) * (1.0 - x_w)
    rho_w = (pressure_pa * _MOLAR_MASS_H2O / (z_air * _GAS_R * temp_k)) * x_w

    return 1.0 + (rho_a / rho_axs) * n_axs_minus_1 + (rho_w / rho_ws) * n_ws_minus_1


def apply_air_compensation(vacuum_mm: float, n_air: float) -> float:
    """Convert vacuum optical displacement in mm to air-compensated geometric distance in mm."""
    if n_air <= 0.0 or not math.isfinite(n_air):
        raise ValueError(f"Invalid refractive index n_air: {n_air}")
    return vacuum_mm / n_air
