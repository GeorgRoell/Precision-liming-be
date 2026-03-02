# Liming prescription calculation engine
# nextfarming/geo/liming.py

import math
from typing import Dict, List, Tuple, Optional, Union
import logging


# ---------------------------------------------------------------------------
# Maximum liming rate per application based on soil particle size
# ---------------------------------------------------------------------------
# Formula: max_CaO [t/ha] = (8.7 - 2.7) * exp(-16.8 * MPD) + 2.7
# MPD = Mean Particle Diameter [mm], averaged per USDA texture class
# ---------------------------------------------------------------------------

USDA_MPD_TABLE: Dict[str, float] = {
    "Clay":             0.0020,
    "Silty Clay":       0.0039,
    "Silty Clay Loam":  0.0050,
    "Clay Loam":        0.0105,
    "Sandy Clay":       0.0120,
    "Silt":             0.0124,
    "Silt Loam":        0.0132,
    "Sandy Silt Loam":  0.0183,  # Corresponds to German Uls class (Silt Loam range)
    "Loam":             0.0211,
    "Sandy Clay Loam":  0.0369,
    "Sandy Loam":       0.0640,
    "Loamy Sand":       0.1341,
    "Sand":             0.2456,
}


def calculate_max_lime_rate_from_mpd(mpd: float) -> float:
    """
    Calculate the maximum liming rate (CaO equivalent) for a single application
    directly from a known MPD value.

    Formula: max_rate [t CaO/ha] = (8.7 - 2.7) * exp(-16.8 * MPD) + 2.7

    Args:
        mpd: Mean particle diameter in mm

    Returns:
        Maximum lime rate in kg CaO/ha
    """
    max_rate_t_ha = (8.7 - 2.7) * math.exp(-16.8 * mpd) + 2.7
    return max_rate_t_ha * 1000  # convert t/ha → kg/ha


def calculate_max_lime_rate_cao_kg_ha(usda_texture: str) -> Optional[float]:
    """
    Calculate the maximum liming rate (CaO equivalent) for a single application
    from a USDA soil texture class name.

    Args:
        usda_texture: USDA soil texture class name (e.g. "Sandy Loam", "Clay")

    Returns:
        Maximum lime rate in kg CaO/ha, or None if texture is unknown.
    """
    mpd = USDA_MPD_TABLE.get(usda_texture)
    if mpd is None:
        # Try case-insensitive lookup
        for key, val in USDA_MPD_TABLE.items():
            if key.lower() == usda_texture.lower():
                mpd = val
                break

    if mpd is None:
        return None

    return calculate_max_lime_rate_from_mpd(mpd)

# Import rainfall lookup utility
try:
    from utils.rainfall_lookup import (
        get_rainfall_from_geometry,
        get_annual_rainfall,
        calculate_caco3_loss
    )
    RAINFALL_LOOKUP_AVAILABLE = True
except ImportError:
    RAINFALL_LOOKUP_AVAILABLE = False
    logging.warning("Rainfall lookup utility not available")

logger = logging.getLogger(__name__)

class VDLUFACalculator:
    """VDLUFA method for liming calculation based on German standards.

    Uses a continuous rational-function model fitted to the full German soil
    texture sub-class data (MPD × organic matter × pH) instead of the
    former 5-class piecewise linear approach.

    Reference formula (from R script):
        lx  = ln(MPD)   [x = MPD in mm]
        y   = SOM in g/kg  (API % × 10)
        z   = current soil pH

        int = (-1.32 - 8.64*lx + 0.145*y + 0.0371*lx² - 0.000518*y²
               + 0.0364*y*lx)
              / (1 + 0.101*lx + 0.000439*y + 0.017*lx² - 7.33e-7*y²
                 + 0.000222*y*lx)

        slp = (0.469 - 1.12*lx + 0.0224*y + 0.0128*lx² - 8.45e-5*y²
               + 0.00502*y*lx)
              / (1 + 0.082*lx - 0.00175*y + 0.0144*lx² + 7.71e-6*y²
                 + 0.000208*y*lx)

        lime_CaO_kg_ha = int - slp * z   (kg CaO / ha)
    """

    # Lime type conversion factors (from CaO equivalent to actual lime types)
    LIME_CONVERSION_FACTORS = {
        "CaO": 1.0,              # Pure CaO (reference)
        "CaCO3": 1.785,          # Calcium carbonate (CaCO3/CaO = 100.09/56.08 = 1.785)
        "Ca(OH)2": 1.321,        # Calcium hydroxide (Ca(OH)2/CaO = 74.09/56.08 = 1.321)
        "Quicklime": 1.0,        # Quicklime (CaO)
        "Slaked_lime": 1.321,    # Slaked lime (Ca(OH)2)
        "Agrocarb": 2.381,       # Agrocarb (NV 42, conversion = 100/42 = 2.381)
        "Omya_Calciprill": 1.887    # Omya Calciprill (NV 53, conversion = 100/53 = 1.887)
    }

    # Default SOM (g/kg) used when humus_level is not available from the API
    DEFAULT_SOM_G_KG = 20.0  # 2 % organic matter

    @staticmethod
    def get_mpd_for_texture(soil_texture: str) -> Optional[float]:
        """
        Return the MPD (mm) for a given soil texture string.

        Accepts German texture class codes (e.g. 'Ss', 'Sl2'), USDA class
        names (e.g. 'Sandy Loam'), or NextFarming API formats.  Falls back
        to the USDA_MPD_TABLE via CECCalculator.convert_to_usda_texture().

        Args:
            soil_texture: Any supported soil texture identifier

        Returns:
            MPD in mm, or None if unresolvable
        """
        if not soil_texture:
            return None

        # 1. Direct German class lookup (exact match in the reference table)
        GERMAN_MPD: Dict[str, float] = {
            "Tt": 0.0006, "Tu2": 0.0013, "Tl": 0.0022, "Tu3": 0.0030,
            "Tu4": 0.0036, "Ts2": 0.0037, "Lt3": 0.0039, "Ut4": 0.0057,
            "Lu": 0.0077, "Ut3": 0.0085, "Lt2": 0.0085, "Lts": 0.0105,
            "Ut2": 0.0112, "Uu": 0.0124, "Ts3": 0.0120, "Ls2": 0.0145,
            "Uls": 0.0183, "Ls3": 0.0205, "Ts4": 0.0262, "Us": 0.0275,
            "Slu": 0.0282, "Ls4": 0.0315, "Sl4": 0.0481, "St3": 0.0529,
            "Su4": 0.0549, "Sl3": 0.0684, "Su3": 0.0845, "Sl2": 0.1166,
            "St2": 0.1262, "Su2": 0.1595, "Ss": 0.2456,
        }
        if soil_texture in GERMAN_MPD:
            return GERMAN_MPD[soil_texture]

        # 2. Convert any other format to USDA and look up average MPD
        usda = CECCalculator.convert_to_usda_texture(soil_texture)
        if usda and usda in USDA_MPD_TABLE:
            return USDA_MPD_TABLE[usda]

        # 3. Case-insensitive fallback on USDA_MPD_TABLE
        if usda:
            for key, val in USDA_MPD_TABLE.items():
                if key.lower() == usda.lower():
                    return val

        return None

    @staticmethod
    def _vdlufa_rational_formula(mpd: float, som_g_kg: float, current_ph: float) -> float:
        """
        Core VDLUFA continuous rational-function formula.

        Args:
            mpd:        Mean particle diameter (mm)
            som_g_kg:   Soil organic matter (g/kg)
            current_ph: Current soil pH

        Returns:
            Lime requirement in kg CaO/ha (0 if result is negative)
        """
        lx = math.log(mpd)   # natural log of MPD
        y  = som_g_kg
        z  = current_ph

        lx2 = lx * lx
        y2  = y * y
        ylx = y * lx

        intercept = (
            (-1.32 - 8.64*lx + 0.145*y + 0.0371*lx2
             - 0.000518*y2 + 0.0364*ylx)
            /
            (1 + 0.101*lx + 0.000439*y + 0.017*lx2
             - 7.33e-7*y2 + 0.000222*ylx)
        )

        slope = (
            (0.469 - 1.12*lx + 0.0224*y + 0.0128*lx2
             - 8.45e-5*y2 + 0.00502*ylx)
            /
            (1 + 0.082*lx - 0.00175*y + 0.0144*lx2
             + 7.71e-6*y2 + 0.000208*ylx)
        )

        lime_cao_t_ha = intercept - slope * z
        return max(0.0, lime_cao_t_ha * 1000)  # convert t CaO/ha → kg CaO/ha

    @staticmethod
    def convert_lime_type(cao_equivalent: float, target_lime_type: str = "CaCO3") -> float:
        """
        Convert CaO equivalent to specific lime type.

        Args:
            cao_equivalent: Lime requirement in CaO equivalent (kg/ha)
            target_lime_type: Target lime type for conversion

        Returns:
            Converted lime requirement in kg/ha
        """
        if target_lime_type in VDLUFACalculator.LIME_CONVERSION_FACTORS:
            return cao_equivalent * VDLUFACalculator.LIME_CONVERSION_FACTORS[target_lime_type]
        else:
            return cao_equivalent  # Default to CaO if unknown type

    @staticmethod
    def reverse_calculate_ph(
        lime_kg_ha: float,
        soil_texture: str,
        som_percent: float,
        lime_type: str = "CaO",
        current_ph: float = None
    ) -> float:
        """
        Reverse-calculate the pH achievable with a given lime amount.

        Uses binary search against _vdlufa_rational_formula to find the pH
        at which the formula would produce exactly lime_kg_ha.

        Args:
            lime_kg_ha:   Lime applied in kg/ha (in lime_type units)
            soil_texture: Soil texture (any supported format)
            som_percent:  Soil organic matter in % (API value)
            lime_type:    Lime product type
            current_ph:   Current soil pH

        Returns:
            Estimated achieved pH, or current_ph if calculation not possible
        """
        if current_ph is None or lime_kg_ha <= 0:
            return current_ph if current_ph is not None else 6.5

        mpd = VDLUFACalculator.get_mpd_for_texture(soil_texture)
        if mpd is None:
            return current_ph

        som_g_kg = (som_percent * 10) if som_percent is not None else VDLUFACalculator.DEFAULT_SOM_G_KG

        # Convert applied lime back to CaO equivalent (kg/ha → t/ha for formula)
        conv = VDLUFACalculator.LIME_CONVERSION_FACTORS.get(lime_type, 1.0)
        lime_cao_t_ha = (lime_kg_ha / conv) / 1000  # kg/ha → t/ha

        # The formula is linear in z: lime_t_ha = int - slp*z  →  z = (int - lime_t_ha) / slp
        lx  = math.log(mpd)
        y   = som_g_kg
        lx2 = lx * lx
        y2  = y * y
        ylx = y * lx

        slope = (
            (0.469 - 1.12*lx + 0.0224*y + 0.0128*lx2
             - 8.45e-5*y2 + 0.00502*ylx)
            /
            (1 + 0.082*lx - 0.00175*y + 0.0144*lx2
             + 7.71e-6*y2 + 0.000208*ylx)
        )
        intercept = (
            (-1.32 - 8.64*lx + 0.145*y + 0.0371*lx2
             - 0.000518*y2 + 0.0364*ylx)
            /
            (1 + 0.101*lx + 0.000439*y + 0.017*lx2
             - 7.33e-7*y2 + 0.000222*ylx)
        )

        if slope == 0:
            return current_ph

        achieved_ph = (intercept - lime_cao_t_ha) / slope
        # Clamp to a sensible pH range
        return max(current_ph, min(achieved_ph, 9.0))

    @staticmethod
    def calculate_lime_requirement(
        current_ph: float,
        soil_texture: str,
        som_percent: Optional[float],
        lime_type: str = "CaO",
        liming_mode: str = "pH Improvement",
        caco3_loss_kg_ha: Optional[float] = None,
        nv: float = 100.0
    ) -> float:
        """
        Calculate lime requirement using the VDLUFA rational-function method.

        Args:
            current_ph:       Current soil pH
            soil_texture:     Soil texture (any supported format)
            som_percent:      Soil organic matter in % from API (converted to g/kg internally)
            lime_type:        Target lime product type
            liming_mode:      "pH Improvement", "pH Maintenance", or "Automatic"
            caco3_loss_kg_ha: Annual CaCO3 leaching loss (kg/ha) for maintenance mode
            nv:               Neutralizing value of the lime product (%)

        Returns:
            Lime requirement in kg/ha for the specified lime type
        """
        # Resolve MPD from soil texture
        mpd = VDLUFACalculator.get_mpd_for_texture(soil_texture)
        if mpd is None:
            logger.warning(f"VDLUFA: Cannot resolve MPD for texture '{soil_texture}', returning 0")
            return 0.0

        # Convert SOM: API % → g/kg  (1 % = 10 g/kg)
        som_g_kg = (som_percent * 10) if som_percent is not None else VDLUFACalculator.DEFAULT_SOM_G_KG
        if som_percent is None:
            logger.info(f"VDLUFA: humus_level not available, using default SOM = {VDLUFACalculator.DEFAULT_SOM_G_KG} g/kg")

        # Maintenance mode — based on leaching loss, not pH deficit
        # This applies to both explicit "pH Maintenance" and "Automatic" mode when CaCO3 loss is available
        if liming_mode in ["pH Maintenance", "Automatic"] and caco3_loss_kg_ha is not None:
            # Convert CaCO3 loss to CaO equivalent
            cao_loss_kg_ha = caco3_loss_kg_ha / VDLUFACalculator.LIME_CONVERSION_FACTORS["CaCO3"]
            # Convert CaO to the specified lime_type (same as improvement mode)
            lime_requirement = VDLUFACalculator.convert_lime_type(cao_loss_kg_ha, lime_type)
            logger.warning(f"🔵 MAINTENANCE PATH: CaCO3={caco3_loss_kg_ha}, CaO={cao_loss_kg_ha:.2f}, lime_type={lime_type}, result={lime_requirement:.2f}")
            return lime_requirement

        # Explicit pH Maintenance without rainfall data
        if liming_mode == "pH Maintenance":
            logger.warning("🔴 MAINTENANCE NO DATA: returning 0")
            return 0.0

        # Improvement mode (or Automatic without CaCO3 data) — use rational formula
        logger.warning(f"🟢 IMPROVEMENT PATH: pH={current_ph}, lime_type={lime_type}")
        cao_kg_ha = VDLUFACalculator._vdlufa_rational_formula(mpd, som_g_kg, current_ph)
        logger.warning(f"🟢 IMPROVEMENT RESULT: CaO={cao_kg_ha:.2f}")

        logger.info(
            f"VDLUFA: texture={soil_texture}, MPD={mpd:.4f} mm, "
            f"SOM={som_g_kg:.1f} g/kg, pH={current_ph} → {cao_kg_ha:.1f} kg CaO/ha"
        )

        return VDLUFACalculator.convert_lime_type(cao_kg_ha, lime_type)


class CECCalculator:
    """CEC (Cation Exchange Capacity) method for liming calculation."""

    # Soil texture to CEC mapping (loaded from CSV)
    SOIL_CEC_VALUES = {}

    @classmethod
    def load_cec_data(cls, csv_path: str = None):
        """
        Load CEC values from CSV file.

        Args:
            csv_path: Path to soil_cec.csv file. If None, uses default location.
        """
        import csv
        from pathlib import Path

        if csv_path is None:
            # Try to find soil_cec.csv in the project root
            csv_path = Path(__file__).parent.parent / "soil_cec.csv"

        if not Path(csv_path).exists():
            print(f"Warning: CEC data file not found at {csv_path}")
            return False

        try:
            with open(csv_path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    soil_type = row['Soil'].strip()
                    cec_value = float(row['CEC'])
                    cls.SOIL_CEC_VALUES[soil_type] = cec_value
            print(f"✅ Loaded CEC data for {len(cls.SOIL_CEC_VALUES)} soil types")
            return True
        except Exception as e:
            print(f"Error loading CEC data: {e}")
            return False

    # Mapping from various soil texture formats to USDA soil types
    # This mapping is used for CEC method to convert any input format to USDA standard
    TEXTURE_TO_USDA_MAPPING = {
        # VDLUFA German soil types → USDA
        "Sand": "Sand",
        "Schwach Lehm Sand": "Sandy Loam",
        "Stark Lehmiger Sand": "Loamy Sand",
        "Sandiger Schl Lehm": "Sandy Silt Loam",
        "Toniger Lehm b.Ton": "Clay Loam",
        # NextFarming uppercase format → USDA
        "SAND": "Sand",
        "SLIGHTLY_LOAMY_SAND": "Loamy Sand",
        "VERY_LOAMY_SAND": "Loamy Sand",
        "SANDY_LOAM": "Sandy Loam",
        "SILTY_LOAM": "Silt Loam",
        "CLAYEY_LOAM": "Clay Loam",
        "SLIGHTLY_CLAYEY_LOAM": "Clay Loam",
        "LOAMY_CLAY": "Clay Loam",
        "SILTY_CLAY": "Silty Clay",
        "SANDY_CLAY": "Sandy Clay",
        "CLAY": "Clay",
        "BOG": "Organic",
        "HALF_BOG_SOIL": "Organic",
        # English lowercase variations → USDA
        "sand": "Sand",
        "clay": "Clay",
        "clayey loam": "Clay Loam",
        "loamy clay": "Clay Loam",
        "sandy loam": "Sandy Loam",
        "silty clay": "Silty Clay",
        "silty loam": "Silt Loam",
        "slightly loamy sand": "Loamy Sand",
        "very loamy sand": "Loamy Sand",
        "slightly clayey loam": "Clay Loam",
        "sandy clay": "Sandy Clay",
        "sandy clay loam": "Sandy Clay Loam",
        "silt": "Silt",
        "organic": "Organic",
        # Direct USDA names (pass-through)
        "Loamy Sand": "Loamy Sand",
        "Sandy Loam": "Sandy Loam",
        "Sandy Silt Loam": "Sandy Silt Loam",
        "Silt Loam": "Silt Loam",
        "Clay Loam": "Clay Loam",
        "Sandy Clay": "Sandy Clay",
        "Silty Clay": "Silty Clay",
        "Sandy Clay Loam": "Sandy Clay Loam",
        "Loam": "Loam",
        "Silt": "Silt",
        "Organic": "Organic"
    }

    @classmethod
    def convert_to_usda_texture(cls, soil_texture: str) -> str:
        """
        Convert any soil texture format to USDA standard format.

        Args:
            soil_texture: Soil texture in any format (NextFarming, VDLUFA, English, etc.)

        Returns:
            USDA soil texture name, or original if no mapping found
        """
        if not soil_texture:
            return None

        # Try direct mapping
        usda_texture = cls.TEXTURE_TO_USDA_MAPPING.get(soil_texture)
        if usda_texture:
            return usda_texture

        # If not found, return original (might already be USDA format)
        return soil_texture

    @classmethod
    def get_cec_for_texture(cls, soil_texture: str) -> float:
        """
        Get CEC value for a given soil texture.

        Args:
            soil_texture: Soil texture name (any format)

        Returns:
            CEC value or default of 15.0 if not found
        """
        # Ensure data is loaded
        if not cls.SOIL_CEC_VALUES:
            cls.load_cec_data()

        if not soil_texture:
            return 15.0

        # Convert to USDA format first
        mapped_texture = cls.convert_to_usda_texture(soil_texture)

        # If mapped, get CEC value
        if mapped_texture and mapped_texture in cls.SOIL_CEC_VALUES:
            return cls.SOIL_CEC_VALUES[mapped_texture]

        # Try direct match with CSV
        if soil_texture in cls.SOIL_CEC_VALUES:
            return cls.SOIL_CEC_VALUES[soil_texture]

        # Try case-insensitive match
        for key, value in cls.SOIL_CEC_VALUES.items():
            if key.lower() == soil_texture.lower():
                return value

        # Try partial matching for common patterns
        texture_lower = soil_texture.lower()
        if 'organic' in texture_lower:
            return cls.SOIL_CEC_VALUES.get('Organic', 100)
        elif 'clay loam' in texture_lower:
            return cls.SOIL_CEC_VALUES.get('Clay Loam', 25)
        elif 'sandy clay loam' in texture_lower:
            return cls.SOIL_CEC_VALUES.get('Sandy Clay Loam', 30)
        elif 'silty clay' in texture_lower:
            return cls.SOIL_CEC_VALUES.get('Silty Clay', 30)
        elif 'sandy clay' in texture_lower:
            return cls.SOIL_CEC_VALUES.get('Sandy Clay', 20)
        elif 'clay' in texture_lower:
            return cls.SOIL_CEC_VALUES.get('Clay', 40)
        elif 'sandy loam' in texture_lower:
            return cls.SOIL_CEC_VALUES.get('Sandy Loam', 10)
        elif 'sandy silt loam' in texture_lower:
            return cls.SOIL_CEC_VALUES.get('Sandy Silt Loam', 20)
        elif 'silt loam' in texture_lower:
            return cls.SOIL_CEC_VALUES.get('Silt Loam', 20)
        elif 'loamy sand' in texture_lower:
            return cls.SOIL_CEC_VALUES.get('Loamy Sand', 15)
        elif 'silt' in texture_lower:
            return cls.SOIL_CEC_VALUES.get('Silt', 15)
        elif 'sand' in texture_lower:
            return cls.SOIL_CEC_VALUES.get('Sand', 5)

        # Default fallback
        print(f"Warning: No CEC value found for texture '{soil_texture}', using default 15.0")
        return 15.0

    @staticmethod
    def calculate_lime_requirement(
        current_ph: float,
        target_ph: float,
        cec_soil: float,
        tillage_depth: float,
        nv: float,
        dose: float = 1.0,
        s_cec_percentage: float = None,
        modified_s_cec: float = None,
        liming_mode: str = "pH Improvement",
        caco3_loss_kg_ha: float = None,
        fine_dry_soil: float = None  # Deprecated - kept for backward compatibility
    ) -> float:
        """
        Calculate lime requirement using CEC method.

        Args:
            current_ph: Current soil pH
            target_ph: Target pH to achieve
            cec_soil: Cation Exchange Capacity of soil
            tillage_depth: Tillage depth in cm (replaces fine_dry_soil)
            nv: Neutralizing Value
            dose: Dose factor (default 1.0)
            s_cec_percentage: Current S/CEC percentage
            modified_s_cec: User-modified S/CEC percentage
            liming_mode: Liming strategy ("pH Improvement", "pH Maintenance", "Automatic")
            caco3_loss_kg_ha: Optional CaCO3 loss from leaching (kg/ha/year). If provided and liming_mode is "pH Maintenance", this will be used directly.
            fine_dry_soil: Deprecated parameter - use tillage_depth instead

        Returns:
            Lime requirement in kg/ha
        """

        # Calculate fine_dry_soil from tillage_depth
        # Formula: fine_dry_soil = 10000 * (tillage_depth/100) * 1.5
        # Simplified: fine_dry_soil = 150 * tillage_depth
        if fine_dry_soil is None:
            calculated_fine_dry_soil = 150 * tillage_depth
            logger.info(f"CEC: Calculated fine_dry_soil = {calculated_fine_dry_soil} from tillage_depth = {tillage_depth} cm")
        else:
            # Backward compatibility: use provided fine_dry_soil if given
            calculated_fine_dry_soil = fine_dry_soil
            logger.warning(f"CEC: Using deprecated fine_dry_soil parameter = {fine_dry_soil}")

        # Adjust target pH based on liming mode
        effective_target_ph = target_ph

        if liming_mode == "pH Maintenance":
            # For pH Maintenance, first check if pH is already at or above target
            if current_ph >= target_ph:
                logger.info(f"CEC pH Maintenance: current pH ({current_ph}) is at or above target ({target_ph}) - no lime needed")
                return 0.0

            # For pH Maintenance, ONLY use rainfall-based CaCO3 loss calculation
            if caco3_loss_kg_ha is not None:
                # Calculation sequence: CaCO3 → CaO → Product with NV
                # Step 1: Convert CaCO3 loss to CaO equivalent
                cao_loss_kg_ha = caco3_loss_kg_ha / 1.785

                # Step 2: Apply NV to CaO (NV is relative to CaO)
                lime_requirement = cao_loss_kg_ha * (100 / nv)

                logger.info(f"CEC pH Maintenance: CaCO3 loss {caco3_loss_kg_ha} kg/ha → CaO {cao_loss_kg_ha:.1f} kg/ha → Product {lime_requirement:.1f} kg/ha (NV={nv}%)")
                return lime_requirement
            else:
                # No rainfall data available - cannot calculate maintenance
                logger.warning(f"CEC pH Maintenance: No rainfall data available - returning 0")
                return 0.0

        elif liming_mode == "Automatic":
            # Automatic: use maintenance if at target, improvement if below, nothing if above
            if current_ph > target_ph:
                return 0.0  # No lime needed if pH is above target
            elif current_ph >= target_ph - 0.1:  # Within 0.1 of target
                # Use rainfall-based maintenance if available
                if caco3_loss_kg_ha is not None:
                    # Convert CaCO3 loss to CaO, then apply NV
                    cao_loss_kg_ha = caco3_loss_kg_ha / 1.785
                    lime_requirement = cao_loss_kg_ha * (100 / nv)
                    logger.info(f"CEC Automatic (Maintenance): CaCO3 loss {caco3_loss_kg_ha} kg/ha → CaO {cao_loss_kg_ha:.1f} kg/ha → Product {lime_requirement:.1f} kg/ha (NV={nv}%)")
                    return lime_requirement
                else:
                    # Fallback to pH increment method
                    effective_target_ph = current_ph + 0.1  # Maintenance
            else:
                effective_target_ph = target_ph  # Improvement

        if modified_s_cec is None or s_cec_percentage is None:
            # Standard calculation without S/CEC modification
            return CECCalculator._calculate_standard(
                current_ph, effective_target_ph, cec_soil, calculated_fine_dry_soil, nv, dose
            )
        else:
            # Calculation with S/CEC modification
            return CECCalculator._calculate_with_modified_s_cec(
                current_ph, effective_target_ph, cec_soil, calculated_fine_dry_soil, nv, dose,
                s_cec_percentage, modified_s_cec
            )

    @staticmethod
    def reverse_calculate_ph(
        lime_kg_ha: float,
        current_ph: float,
        cec_soil: float,
        tillage_depth: float,
        nv: float,
        dose: float = 1.0,
        fine_dry_soil: float = None  # Deprecated - kept for backward compatibility
    ) -> float:
        """
        Reverse-calculate the target pH that will be achieved with a given lime amount.

        Args:
            lime_kg_ha: Lime application rate in kg/ha
            current_ph: Current soil pH
            cec_soil: Cation Exchange Capacity of soil
            tillage_depth: Tillage depth in cm
            nv: Neutralizing Value
            dose: Dose factor
            fine_dry_soil: Deprecated - use tillage_depth instead

        Returns:
            Expected target pH after lime application
        """
        if lime_kg_ha <= 0:
            return current_ph

        # Calculate fine_dry_soil from tillage_depth
        if fine_dry_soil is None:
            calculated_fine_dry_soil = 150 * tillage_depth
        else:
            calculated_fine_dry_soil = fine_dry_soil

        # Reverse the formula to solve for target pH
        # Original: lime_kg_ha = (numerator / (nv*10)) * ((target_ph - current_ph) * dose) / 0.5
        # Simplified: lime_kg_ha = K * (target_ph - current_ph) * dose
        # Where K = numerator / (nv*10) / 0.5

        numerator = (cec_soil * 150 / 3500) * calculated_fine_dry_soil
        K = numerator / (nv * 10) / 0.5

        # Solve for target_ph:
        # lime_kg_ha = K * (target_ph - current_ph) * dose
        # lime_kg_ha / (K * dose) = target_ph - current_ph
        # target_ph = current_ph + lime_kg_ha / (K * dose)

        if K * dose == 0:
            return current_ph

        target_ph = current_ph + (lime_kg_ha / (K * dose))

        return target_ph

    @staticmethod
    def _calculate_standard(
        current_ph: float,
        target_ph: float,
        cec_soil: float,
        fine_dry_soil: float,
        nv: float,
        dose: float
    ) -> float:
        """Standard CEC calculation."""

        if current_ph >= target_ph:
            return 0.0

        # Formula: (numerator / (nv * 10) * (ph_difference * dose) / 0.5)
        # Where: numerator = (CEC Soil * 150/3500) * fine_dry_soil
        numerator = (cec_soil * 150 / 3500) * fine_dry_soil
        ph_difference = target_ph - current_ph

        # New formula: divide by (NV*10), multiply by pH difference and dose, then divide by 0.5
        lime_requirement = (numerator / (nv * 10)) * (ph_difference * dose) / 0.5

        # Debug logging
        print(f"\n=== CEC CALCULATION DEBUG ===")
        print(f"Current pH: {current_ph}")
        print(f"Target pH: {target_ph}")
        print(f"CEC Soil: {cec_soil}")
        print(f"Fine & dry soil: {fine_dry_soil}")
        print(f"NV: {nv}")
        print(f"Dose: {dose}")
        print(f"---")
        print(f"CEC * 150/3500 = {cec_soil * 150 / 3500}")
        print(f"Numerator = {numerator}")
        print(f"Numerator / (NV*10) = {numerator / (nv * 10)}")
        print(f"pH difference = {ph_difference}")
        print(f"(Numerator / (NV*10)) * (pH diff * Dose) = {(numerator / (nv * 10)) * (ph_difference * dose)}")
        print(f"Result (after dividing by 0.5) = {lime_requirement} kg/ha")
        print(f"=============================\n")

        return max(0.0, lime_requirement)

    @staticmethod
    def _calculate_with_modified_s_cec(
        current_ph: float,
        target_ph: float,
        cec_soil: float,
        fine_dry_soil: float,
        nv: float,
        dose: float,
        s_cec_percentage: float,
        modified_s_cec: float
    ) -> float:
        """CEC calculation with modified S/CEC percentage."""

        # Calculate pH corresponding to modified S/CEC
        # This is a simplified mapping - you may need to provide the actual S/CEC to pH conversion
        calculated_s_cec_ph = CECCalculator._s_cec_to_ph(modified_s_cec)

        # Calculate average pH
        average_ph = (current_ph + calculated_s_cec_ph) / 2

        if average_ph > target_ph:
            return 0.0

        # Calculate for current pH
        qty_current = CECCalculator._calculate_standard(
            current_ph, target_ph, cec_soil, fine_dry_soil, nv, dose
        )

        # Calculate for S/CEC pH
        qty_s_cec = CECCalculator._calculate_standard(
            calculated_s_cec_ph, target_ph, cec_soil, fine_dry_soil, nv, dose
        )

        # Return average
        return (qty_current + qty_s_cec) / 2

    @staticmethod
    def _s_cec_to_ph(s_cec_percentage: float) -> float:
        """
        Convert S/CEC percentage to pH value.
        This is a simplified conversion - you may need to provide the actual mapping.
        """
        # Example conversion (this needs to be adjusted based on your actual data)
        # Assuming linear relationship for now
        if s_cec_percentage <= 50:
            return 4.5 + (s_cec_percentage / 50) * 2.0  # pH 4.5 to 6.5
        else:
            return 6.5 + ((s_cec_percentage - 50) / 50) * 1.5  # pH 6.5 to 8.0


class LimingPrescription:
    """Main class for generating liming prescriptions."""

    def __init__(self, method: str = "VDLUFA"):
        """
        Initialize liming prescription calculator.

        Args:
            method: Calculation method ("VDLUFA" or "CEC")
        """
        self.method = method
        self.vdlufa = VDLUFACalculator()
        self.cec = CECCalculator()

    def _determine_zone_calculator(self, sample: Dict, method_params: Dict) -> str:
        """
        Determine which calculator to use for a specific zone.

        For VDLUFA countries in Automatic mode, routes based on whether zone needs
        improvement (VDLUFA) or maintenance (CEC with new formula).

        Args:
            sample: Zone/sample data
            method_params: Calculation parameters

        Returns:
            "VDLUFA" or "CEC" - which calculator to use for this zone
        """
        liming_mode = method_params.get('liming_mode', 'pH Improvement')

        # CEC method always uses CEC
        if self.method == "CEC":
            return "CEC"

        # VDLUFA method routing logic
        if liming_mode == "pH Improvement":
            return "VDLUFA"
        elif liming_mode == "pH Maintenance":
            return "VDLUFA"  # VDLUFA handles its own maintenance using CaCO3 leaching
        elif liming_mode == "Automatic":
            # For VDLUFA method, always use VDLUFA calculator
            # It will internally decide whether to use improvement or maintenance formulas
            return "VDLUFA"
        else:
            return "VDLUFA"  # Default fallback

    def calculate_prescription(
        self,
        soil_data: List[Dict],
        method_params: Dict
    ) -> List[Dict]:
        """
        Calculate liming prescription for multiple zones/samples.

        Args:
            soil_data: List of soil sample data dictionaries
            method_params: Parameters specific to the chosen method

        Returns:
            List of prescription results with lime requirements
        """

        results = []

        for sample in soil_data:
            # Determine which calculator to use for THIS specific zone
            zone_calculator = self._determine_zone_calculator(sample, method_params)

            # Determine which soil texture will be used for calculation (needed for CaCO3 loss calc)
            # Use texture mapping appropriate for the calculator we'll actually use
            original_texture = sample.get('soil_texture')
            if zone_calculator == "VDLUFA":
                # VDLUFA now accepts any texture format directly via get_mpd_for_texture
                actual_texture_used = original_texture or method_params.get('default_soil_texture', 'Sandy Loam')
            else:  # CEC method
                if original_texture is None:
                    # Use USDA default texture
                    actual_texture_used = method_params.get('default_soil_texture', 'Sandy Loam')
                else:
                    # Convert any texture format (NextFarming, VDLUFA, English) to USDA standard
                    actual_texture_used = CECCalculator.convert_to_usda_texture(original_texture)
                logger.info(f"CEC method: Converted texture '{original_texture}' → '{actual_texture_used}' (USDA format)")

            # Lookup annual rainfall and calculate CaCO3 loss BEFORE prescription calculation
            annual_rainfall_mm = None
            caco3_loss_data = None

            logger.info(f"=== Processing zone {sample.get('zone_name', 'Unknown')} ===")
            boundary_value = sample.get('boundary')
            logger.info(f"Boundary present: {boundary_value is not None}")
            if boundary_value:
                logger.info(f"Boundary type: {type(boundary_value).__name__}, has 'type' key: {'type' in boundary_value if isinstance(boundary_value, dict) else 'N/A'}")
            else:
                logger.warning(f"⚠️ Zone {sample.get('zone_name', 'Unknown')} has NO boundary data")
            logger.info(f"RAINFALL_LOOKUP_AVAILABLE: {RAINFALL_LOOKUP_AVAILABLE}")

            if RAINFALL_LOOKUP_AVAILABLE and sample.get('boundary'):
                try:
                    logger.info(f"Attempting to get rainfall from geometry...")
                    annual_rainfall_mm = get_rainfall_from_geometry(sample.get('boundary'))
                    logger.info(f"Rainfall lookup result: {annual_rainfall_mm}")

                    if annual_rainfall_mm:
                        logger.info(f"Retrieved rainfall for zone {sample.get('zone_name', 'Unknown')}: {annual_rainfall_mm} mm/year")

                        # Calculate CaCO3 loss from leaching
                        if actual_texture_used and sample.get('ph_value'):
                            logger.info(f"Calculating CaCO3 loss with texture={actual_texture_used}, pH={sample.get('ph_value')}, method={zone_calculator}")
                            caco3_loss_data = calculate_caco3_loss(
                                precipitation_mm=annual_rainfall_mm,
                                soil_texture=actual_texture_used,
                                ph=sample.get('ph_value'),
                                method=zone_calculator  # Use zone-specific calculator method for texture mapping
                            )
                            logger.info(f"CaCO3 loss calculation result: {caco3_loss_data}")
                        else:
                            logger.warning(f"Cannot calculate CaCO3 loss: texture={actual_texture_used}, pH={sample.get('ph_value')}")
                    else:
                        logger.warning(f"Rainfall lookup returned None/0")
                except Exception as e:
                    logger.error(f"Failed to lookup rainfall/calculate CaCO3 loss for zone {sample.get('zone_name', 'Unknown')}: {e}", exc_info=True)
            else:
                if not RAINFALL_LOOKUP_AVAILABLE:
                    logger.warning(f"Rainfall lookup not available (import failed)")
                if not sample.get('boundary'):
                    logger.warning(f"Zone {sample.get('zone_name', 'Unknown')} has no boundary data")

            # Add CaCO3 loss to sample data for use in calculation
            sample_with_caco3 = sample.copy()
            if caco3_loss_data:
                sample_with_caco3['caco3_loss_kg_ha'] = caco3_loss_data.get('caco3_loss')

            # Calculate prescription using zone-specific calculator
            # This allows VDLUFA countries in Automatic mode to use:
            # - VDLUFA for improvement zones
            # - CEC for maintenance zones (new CaCO3 formula)
            if zone_calculator == "VDLUFA":
                lime_requirement, applied_mode, target_ph, was_capped, unlimited_lime_requirement = self._calculate_vdlufa_prescription(sample_with_caco3, method_params)
            else:  # CEC
                # When routing from VDLUFA to CEC, ensure CEC-required parameters exist
                cec_params = method_params.copy()

                # Calculate target_ph from VDLUFA rational formula if not provided
                if 'target_ph' not in cec_params or cec_params.get('target_ph') is None:
                    soil_texture_for_optimal = sample_with_caco3.get('soil_texture') or method_params.get('default_soil_texture', 'Sandy Loam')
                    som_pct = sample_with_caco3.get('humus_level')
                    mpd_opt = VDLUFACalculator.get_mpd_for_texture(soil_texture_for_optimal)
                    if mpd_opt is not None:
                        som_g_kg_opt = (som_pct * 10) if som_pct is not None else VDLUFACalculator.DEFAULT_SOM_G_KG
                        lx = math.log(mpd_opt); y = som_g_kg_opt
                        lx2 = lx*lx; y2 = y*y; ylx = y*lx
                        int_opt = ((-1.32 - 8.64*lx + 0.145*y + 0.0371*lx2 - 0.000518*y2 + 0.0364*ylx)
                                   / (1 + 0.101*lx + 0.000439*y + 0.017*lx2 - 7.33e-7*y2 + 0.000222*ylx))
                        slp_opt = ((0.469 - 1.12*lx + 0.0224*y + 0.0128*lx2 - 8.45e-5*y2 + 0.00502*ylx)
                                   / (1 + 0.082*lx - 0.00175*y + 0.0144*lx2 + 7.71e-6*y2 + 0.000208*ylx))
                        optimal_ph = min(max((int_opt / slp_opt) if slp_opt != 0 else 7.0, 5.0), 8.5)
                    else:
                        optimal_ph = 7.0
                    cec_params['target_ph'] = round(optimal_ph, 2)

                # Provide default CEC parameters if missing
                if 'nv' not in cec_params or cec_params.get('nv') is None:
                    # Derive NV from lime_type if available, otherwise default
                    lime_type = method_params.get('lime_type', 'CaCO3')
                    nv_mapping = {
                        'CaO': 179,
                        'CaCO3': 100,
                        'Ca(OH)2': 135,
                        'Agrocarb': 42,
                        'Omya_Calciprill': 53
                    }
                    cec_params['nv'] = nv_mapping.get(lime_type, 100)

                if 'tillage_depth' not in cec_params or cec_params.get('tillage_depth') is None:
                    cec_params['tillage_depth'] = 15.0  # Default 15 cm

                if 'dose' not in cec_params or cec_params.get('dose') is None:
                    cec_params['dose'] = 1.0  # Full dose

                lime_requirement, applied_mode, target_ph, was_capped, unlimited_lime_requirement = self._calculate_cec_prescription(sample_with_caco3, cec_params)

            # Add prescription result
            result = {
                'sample_id': sample.get('id'),
                'sample_name': sample.get('name'),
                'field_id': sample.get('field_id'),
                'field_name': sample.get('field_name', 'Unknown Field'),
                'zone_name': sample.get('zone_name', 'Main Zone'),
                'zone_area': sample.get('area'),  # Zone area for weighted average calculation
                'current_ph': sample.get('ph_value'),
                'target_ph': target_ph,
                'was_capped': was_capped,
                'soil_texture': actual_texture_used,  # Show the texture actually used for calculation
                'original_soil_texture': original_texture,  # Keep original for reference
                'organic_matter': sample.get('humus_level'),
                'boundary': sample.get('boundary'),
                'lime_requirement_kg_ha': round(lime_requirement, 2),
                'unlimited_lime_requirement_kg_ha': round(unlimited_lime_requirement, 2),  # Uncapped calculated rate
                'method': self.method,
                'calculation_params': method_params,
                'applied_mode': applied_mode,  # Track which mode was actually applied
                'annual_rainfall_mm': annual_rainfall_mm,  # Annual rainfall data
                'caco3_loss_kg_ha_year': caco3_loss_data.get('caco3_loss') if caco3_loss_data else None  # CaCO3 leaching loss
            }

            results.append(result)

        return results

    def _calculate_vdlufa_prescription(self, sample: Dict, params: Dict) -> Tuple[float, str, float, bool, float]:
        """Calculate using VDLUFA method.

        Returns:
            Tuple of (lime_requirement, applied_mode, target_ph, was_capped, unlimited_lime_requirement)
        """
        current_ph = sample.get('ph_value')
        soil_texture = sample.get('soil_texture')
        som_percent = sample.get('humus_level')  # API provides % (e.g. 2.5)
        lime_type = params.get('lime_type', 'CaCO3')
        max_rate = params.get('max_application_rate')
        liming_mode = params.get('liming_mode', 'pH Improvement')
        nv = params.get('nv', 100.0)

        # Handle missing pH
        if current_ph is None:
            return 0.0, "N/A", None, False, 0.0

        # Fall back to default texture if missing
        if soil_texture is None:
            soil_texture = params.get('default_soil_texture', 'Sandy Loam')

        # Resolve MPD to determine optimal pH via the formula intercept/slope
        # (optimal pH ≈ pH where formula output = 0, i.e. int - slp*z = 0 → z = int/slp)
        mpd = VDLUFACalculator.get_mpd_for_texture(soil_texture)
        som_g_kg = (som_percent * 10) if som_percent is not None else VDLUFACalculator.DEFAULT_SOM_G_KG

        if mpd is not None:
            lx  = math.log(mpd)
            y   = som_g_kg
            lx2 = lx * lx
            y2  = y * y
            ylx = y * lx
            intercept = (
                (-1.32 - 8.64*lx + 0.145*y + 0.0371*lx2
                 - 0.000518*y2 + 0.0364*ylx)
                / (1 + 0.101*lx + 0.000439*y + 0.017*lx2
                   - 7.33e-7*y2 + 0.000222*ylx)
            )
            slope = (
                (0.469 - 1.12*lx + 0.0224*y + 0.0128*lx2
                 - 8.45e-5*y2 + 0.00502*ylx)
                / (1 + 0.082*lx - 0.00175*y + 0.0144*lx2
                   + 7.71e-6*y2 + 0.000208*ylx)
            )
            # Optimal pH: the pH at which lime requirement reaches 0
            optimal_ph = (intercept / slope) if slope != 0 else 7.0
            optimal_ph = round(min(max(optimal_ph, 5.0), 8.5), 2)
        else:
            optimal_ph = 7.0  # safe fallback

        # Determine applied mode label and check if lime is needed
        if liming_mode == "Automatic":
            if current_ph > optimal_ph:
                applied_mode = "None (pH above optimal)"
                # No lime needed - pH is already above target
                return 0.0, applied_mode, optimal_ph, False, 0.0
            elif current_ph >= optimal_ph - 0.1:
                applied_mode = "Maintenance"
            else:
                applied_mode = "Improvement"
        elif liming_mode == "pH Maintenance":
            if current_ph >= optimal_ph:
                applied_mode = "None (pH at/above optimal)"
                # No lime needed - pH is already at or above target
                return 0.0, applied_mode, optimal_ph, False, 0.0
            else:
                applied_mode = "Maintenance"
        else:
            applied_mode = "Improvement"

        # Calculate lime requirement
        # Only pass CaCO3 loss if this specific zone should use maintenance (not just if mode is Automatic)
        should_use_maintenance = (liming_mode == "pH Maintenance") or (liming_mode == "Automatic" and current_ph >= optimal_ph - 0.1)
        caco3_loss = sample.get('caco3_loss_kg_ha') if should_use_maintenance else None
        lime_req = self.vdlufa.calculate_lime_requirement(
            current_ph, soil_texture, som_percent, lime_type, liming_mode, caco3_loss, nv
        )

        # Store the uncapped value
        unlimited_lime_req = lime_req

        # Target pH
        if liming_mode == "pH Maintenance":
            target_ph = current_ph
        else:
            target_ph = optimal_ph

        # --- Soil-texture-based maximum rate cap ---
        # Use the already-resolved MPD directly (works for German codes, USDA, and API formats)
        if mpd is not None:
            max_rate_cao_kg_ha = calculate_max_lime_rate_from_mpd(mpd)
            max_rate_for_lime_type = VDLUFACalculator.convert_lime_type(max_rate_cao_kg_ha, lime_type)
        else:
            max_rate_for_lime_type = None

        # Apply user-defined max_rate (takes precedence if stricter)
        effective_max = max_rate_for_lime_type
        if max_rate is not None:
            effective_max = min(max_rate, effective_max) if effective_max is not None else max_rate

        was_capped = False
        if effective_max is not None and lime_req > effective_max:
            lime_req = effective_max
            was_capped = True
            if liming_mode != "pH Maintenance":
                target_ph = VDLUFACalculator.reverse_calculate_ph(
                    lime_req, soil_texture, som_percent, lime_type, current_ph
                )

        return lime_req, applied_mode, target_ph, was_capped, unlimited_lime_req

    def _calculate_cec_prescription(self, sample: Dict, params: Dict) -> Tuple[float, str, float, bool, float]:
        """Calculate using CEC method.

        Returns:
            Tuple of (lime_requirement, applied_mode, target_ph, was_capped, unlimited_lime_requirement)
        """
        current_ph = sample.get('ph_value')
        target_ph = params.get('target_ph', 6.5)
        soil_texture = sample.get('soil_texture')
        max_rate = params.get('max_application_rate')

        # Get CEC value from CSV based on soil texture
        if soil_texture:
            cec_soil = CECCalculator.get_cec_for_texture(soil_texture)
        else:
            # Use default or user-provided CEC value if no texture available
            cec_soil = params.get('cec_soil', 15.0)

        # Calculate fine_dry_soil from tillage_depth
        tillage_depth = params.get('tillage_depth', 15.0)  # Default 15 cm
        fine_dry_soil_param = params.get('fine_dry_soil')  # Deprecated parameter for backward compatibility

        if fine_dry_soil_param is not None:
            # Use provided fine_dry_soil (backward compatibility)
            fine_dry_soil = fine_dry_soil_param
        else:
            # Calculate from tillage_depth: fine_dry_soil = 150 * tillage_depth
            fine_dry_soil = 150 * tillage_depth

        nv = params.get('nv')
        dose = params.get('dose', 1.0)
        s_cec_percentage = params.get('s_cec_percentage')
        modified_s_cec = params.get('modified_s_cec')

        if any(v is None for v in [current_ph, nv]):
            return 0.0, "N/A", None, False, 0.0

        # Get liming mode from parameters
        liming_mode = params.get('liming_mode', 'pH Improvement')

        # Determine which mode will actually be applied
        if liming_mode == "Automatic":
            if current_ph > target_ph:
                applied_mode = "None (pH above target)"
            elif current_ph >= target_ph - 0.1:
                applied_mode = "Maintenance"
            else:
                applied_mode = "Improvement"
        elif liming_mode == "pH Maintenance":
            if current_ph >= target_ph:
                applied_mode = "None (pH at/above target)"
            else:
                applied_mode = "Maintenance"
        else:  # pH Improvement
            applied_mode = "Improvement"

        # Calculate lime requirement (pass CaCO3 loss if available for pH Maintenance or Automatic)
        caco3_loss = sample.get('caco3_loss_kg_ha') if liming_mode in ["pH Maintenance", "Automatic"] else None
        lime_req = self.cec.calculate_lime_requirement(
            current_ph, target_ph, cec_soil, fine_dry_soil, nv, dose,
            s_cec_percentage, modified_s_cec, liming_mode, caco3_loss
        )

        # Store the unlimited (uncapped) lime requirement before any capping
        unlimited_lime_req = lime_req

        # Set achieved target pH based on mode
        if liming_mode == "pH Maintenance":
            # In maintenance mode, target is to maintain current pH
            achieved_target_ph = current_ph
        else:
            # In improvement or automatic mode, target is the user-specified target
            achieved_target_ph = target_ph

        # --- Soil-texture-based maximum rate cap ---
        # Resolve MPD directly from texture (works for all formats incl. German codes)
        mpd_for_cap = VDLUFACalculator.get_mpd_for_texture(soil_texture) if soil_texture else None
        if mpd_for_cap is not None and nv is not None:
            max_rate_cao_kg_ha = calculate_max_lime_rate_from_mpd(mpd_for_cap)
            # Convert CaO cap to product units using NV
            max_rate_for_nv = max_rate_cao_kg_ha * (100 / nv)
        else:
            max_rate_for_nv = None

        # Apply user-defined max_rate (takes precedence if stricter than soil cap)
        effective_max = None
        if max_rate_for_nv is not None:
            effective_max = max_rate_for_nv
        if max_rate is not None:
            effective_max = min(max_rate, effective_max) if effective_max is not None else max_rate

        was_capped = False
        if effective_max is not None and lime_req > effective_max:
            lime_req = effective_max
            was_capped = True
            # Reverse-calculate what pH we'll actually achieve (only for improvement mode)
            if liming_mode != "pH Maintenance":
                achieved_target_ph = CECCalculator.reverse_calculate_ph(
                    lime_req, current_ph, cec_soil, fine_dry_soil, nv, dose
                )
            # For maintenance mode, achieved_target_ph stays as current_ph even when capped

        return lime_req, applied_mode, achieved_target_ph, was_capped, unlimited_lime_req