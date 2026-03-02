"""
Rainfall Lookup Utility
- Primary: Local shapefile lookup (fast, reliable)
- Fallback: USDA ArcGIS ImageServer (if shapefile fails)
"""

import requests
from typing import Optional, Tuple
import logging
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

# Shapefile configuration
SHAPEFILE_PATH = Path(__file__).parent.parent / "data" / "rainfall" / "rainfall_Europe.shp"
RAINFALL_ATTRIBUTE = "mean_rain"  # Attribute containing rainfall in mm/year

# USDA Global Annual Rainfall ImageServer (fallback)
RAINFALL_SERVICE_URL = "https://geo.fas.usda.gov/arcgis2/rest/services/G_Climatology/Annual_Rainfall/ImageServer/identify"

# Shapefile cache
_shapefile_data = None
_spatial_index = None


def _load_shapefile():
    """Load shapefile and create spatial index (cached)."""
    global _shapefile_data, _spatial_index

    if _shapefile_data is not None:
        return _shapefile_data, _spatial_index

    try:
        import fiona
        from shapely.geometry import shape, Point
        from rtree import index

        if not SHAPEFILE_PATH.exists():
            logger.warning(f"Shapefile not found: {SHAPEFILE_PATH}")
            return None, None

        logger.info(f"Loading rainfall shapefile: {SHAPEFILE_PATH}")

        # Load all features
        features = []
        idx = index.Index()

        with fiona.open(SHAPEFILE_PATH) as src:
            for i, feature in enumerate(src):
                geom = shape(feature['geometry'])
                rainfall = feature['properties'].get(RAINFALL_ATTRIBUTE)

                if rainfall is not None:
                    features.append({
                        'geometry': geom,
                        'rainfall': float(rainfall),
                        'bounds': geom.bounds
                    })
                    # Add to spatial index
                    idx.insert(i, geom.bounds)

        _shapefile_data = features
        _spatial_index = idx

        logger.info(f"✅ Loaded {len(features)} rainfall polygons from shapefile")
        return _shapefile_data, _spatial_index

    except ImportError as e:
        logger.error(f"Missing dependencies for shapefile lookup: {e}")
        logger.error("Install with: pip install fiona shapely rtree")
        return None, None
    except Exception as e:
        logger.error(f"Failed to load shapefile: {e}", exc_info=True)
        return None, None


@lru_cache(maxsize=1000)
def get_rainfall_from_shapefile(longitude: float, latitude: float) -> Optional[float]:
    """
    Get rainfall from local shapefile (FAST method).

    Args:
        longitude: Longitude in decimal degrees (WGS84)
        latitude: Latitude in decimal degrees (WGS84)

    Returns:
        Annual rainfall in mm/year, or None if not found
    """
    try:
        from shapely.geometry import Point

        features, spatial_idx = _load_shapefile()

        if features is None or spatial_idx is None:
            return None

        point = Point(longitude, latitude)

        # Use spatial index to find candidate polygons
        candidates = list(spatial_idx.intersection((longitude, latitude, longitude, latitude)))

        # Check which polygon actually contains the point
        for idx in candidates:
            if idx < len(features):
                feature = features[idx]
                if feature['geometry'].contains(point):
                    rainfall = feature['rainfall']
                    logger.info(f"✅ Shapefile lookup: ({longitude:.2f}, {latitude:.2f}) = {rainfall} mm/year")
                    return rainfall

        logger.warning(f"Point ({longitude:.2f}, {latitude:.2f}) not found in shapefile")
        return None

    except Exception as e:
        logger.error(f"Shapefile lookup failed: {e}")
        return None


@lru_cache(maxsize=1000)
def get_annual_rainfall(longitude: float, latitude: float) -> Optional[float]:
    """
    Get annual rainfall in mm for a given location.

    Strategy:
    1. Try shapefile lookup first (FAST, ~10ms)
    2. Fall back to USDA API if shapefile fails (SLOW, ~500-2000ms)

    Args:
        longitude: Longitude in decimal degrees (WGS84)
        latitude: Latitude in decimal degrees (WGS84)

    Returns:
        Annual rainfall in mm, or None if lookup fails

    Example:
        >>> rainfall = get_annual_rainfall(12.1, 49.0)  # Regensburg, Germany
        >>> print(f"Annual rainfall: {rainfall} mm")
        Annual rainfall: 658 mm
    """
    # Try shapefile first (fast, local)
    rainfall = get_rainfall_from_shapefile(longitude, latitude)
    if rainfall is not None:
        return rainfall

    # Fall back to USDA API (slow, online)
    logger.info(f"Shapefile lookup failed, trying USDA API for ({longitude:.2f}, {latitude:.2f})")

    try:
        # Construct geometry parameter with spatial reference
        geometry = {
            "x": longitude,
            "y": latitude,
            "spatialReference": {"wkid": 4326}  # WGS84
        }

        params = {
            "geometry": str(geometry).replace("'", '"'),  # Convert to JSON format
            "geometryType": "esriGeometryPoint",
            "returnGeometry": "false",
            "returnCatalogItems": "false",
            "f": "json"
        }

        response = requests.get(RAINFALL_SERVICE_URL, params=params, timeout=5)
        response.raise_for_status()

        data = response.json()

        # Extract pixel value (rainfall in mm)
        pixel_value = data.get("value")

        if pixel_value == "NoData" or pixel_value is None:
            logger.warning(f"No rainfall data available for coordinates: ({longitude}, {latitude})")
            return None

        rainfall_mm = float(pixel_value)
        logger.info(f"📡 USDA API lookup: ({longitude:.2f}, {latitude:.2f}) = {rainfall_mm} mm/year")

        return rainfall_mm

    except requests.RequestException as e:
        logger.error(f"Failed to query rainfall service: {e}")
        return None
    except (KeyError, ValueError, TypeError) as e:
        logger.error(f"Failed to parse rainfall response: {e}")
        return None


def get_rainfall_from_geometry(geometry: dict) -> Optional[float]:
    """
    Extract centroid from GeoJSON geometry and get rainfall.

    Args:
        geometry: GeoJSON geometry object (Point, Polygon, MultiPolygon, etc.)

    Returns:
        Annual rainfall in mm, or None if lookup fails

    Example:
        >>> geometry = {
        ...     "type": "Polygon",
        ...     "coordinates": [[[12.0, 49.0], [12.2, 49.0], [12.2, 49.1], [12.0, 49.1], [12.0, 49.0]]]
        ... }
        >>> rainfall = get_rainfall_from_geometry(geometry)
    """
    try:
        centroid = get_geometry_centroid(geometry)
        if centroid is None:
            return None

        longitude, latitude = centroid
        # Round to 2 decimal places (~1km precision) to ensure all zones in same field get identical rainfall
        # This is appropriate since rainfall data has coarse spatial resolution anyway
        longitude = round(longitude, 2)
        latitude = round(latitude, 2)
        return get_annual_rainfall(longitude, latitude)

    except Exception as e:
        logger.error(f"Failed to get rainfall from geometry: {e}")
        return None


def get_geometry_centroid(geometry: dict) -> Optional[Tuple[float, float]]:
    """
    Calculate centroid of a GeoJSON geometry.

    Args:
        geometry: GeoJSON geometry object

    Returns:
        Tuple of (longitude, latitude), or None if calculation fails
    """
    try:
        geom_type = geometry.get("type")
        coordinates = geometry.get("coordinates")

        if not coordinates:
            return None

        if geom_type == "Point":
            return tuple(coordinates[:2])

        elif geom_type == "Polygon":
            # Use exterior ring (first ring)
            exterior_ring = coordinates[0]
            return calculate_polygon_centroid(exterior_ring)

        elif geom_type == "MultiPolygon":
            # Use first polygon's exterior ring
            first_polygon = coordinates[0]
            exterior_ring = first_polygon[0]
            return calculate_polygon_centroid(exterior_ring)

        else:
            logger.warning(f"Unsupported geometry type: {geom_type}")
            return None

    except Exception as e:
        logger.error(f"Failed to calculate centroid: {e}")
        return None


def calculate_polygon_centroid(ring: list) -> Tuple[float, float]:
    """
    Calculate centroid of a polygon ring using simple average.

    Args:
        ring: List of [lon, lat] coordinate pairs

    Returns:
        Tuple of (longitude, latitude)
    """
    # Simple centroid calculation (average of all points)
    # This is approximate but sufficient for rainfall lookup
    lons = [coord[0] for coord in ring]
    lats = [coord[1] for coord in ring]

    centroid_lon = sum(lons) / len(lons)
    centroid_lat = sum(lats) / len(lats)

    return (centroid_lon, centroid_lat)


# CaCO3 Loss Calculation from Natural Leaching
# ==============================================

# NEW SIMPLIFIED FORMULA:
# CaCO3 Loss (kg/ha/year) = (Rainfall / 1000) × Soil_texture_factor × (pH - 4.0)

# USDA Soil Texture Classification - Leaching Factors
USDA_TEXTURE_FACTORS = {
    'Sand': 150,
    'Loamy Sand': 170,
    'Sandy Loam': 190,
    'Loam': 250,
    'Silt Loam': 260,
    'Silt': 270,
    'Sandy Clay Loam': 290,
    'Clay Loam': 320,
    'Silty Clay Loam': 340,
    'Sandy Clay': 360,
    'Silty Clay': 380,
    'Clay': 400,
    # Case-insensitive variations
    'sand': 150,
    'loamy sand': 170,
    'sandy loam': 190,
    'loam': 250,
    'silt loam': 260,
    'silt': 270,
    'sandy clay loam': 290,
    'clay loam': 320,
    'silty clay loam': 340,
    'sandy clay': 360,
    'silty clay': 380,
    'clay': 400,
}

# VDLUFA German soil texture to USDA mapping (for backward compatibility)
VDLUFA_TO_USDA_TEXTURE = {
    'Sand': 'Sand',
    'Schwach Lehm Sand': 'Loamy Sand',
    'Stark Lehmiger Sand': 'Loamy Sand',
    'Sandiger Schl Lehm': 'Sandy Loam',
    'Lehm': 'Loam',
    'Schluff': 'Silt',
    'Toniger Lehm b.Ton': 'Clay Loam',
    'Ton': 'Clay',
}

# OLD MAPPINGS - DEPRECATED - Kept for reference only
# Will be removed in future version
VDLUFA_TEXTURE_TO_CLAY = {
    'Sand': 5,
    'Schwach Lehm Sand': 12,
    'Stark Lehmiger Sand': 12,
    'Sandiger Schl Lehm': 15,
    'Toniger Lehm b.Ton': 32,
    'Lehm': 20,
    'Schluff': 10,
    'Ton': 60,
}

CEC_TEXTURE_TO_CLAY = {
    'Sand': 5,
    'Loamy Sand': 8,
    'Sandy Loam': 10,
    'Loam': 18,
    'Silt Loam': 15,
    'Silt': 6,
    'Sandy Clay Loam': 27,
    'Clay Loam': 33,
    'Sandy Clay': 42,
    'Silty Clay': 47,
    'Clay': 60,
    'Sandy Silt Loam': 17,
    'Organic': 20,
}


def _normalize_texture_to_usda(soil_texture: str) -> Optional[str]:
    """
    Normalize any soil texture string to USDA format for factor lookup.

    Handles:
    - German VDLUFA names (e.g. 'Lehm', 'Schwach Lehm Sand')
    - NextFarming API uppercase format (e.g. 'SILTY_CLAY', 'SANDY_LOAM')
    - Direct USDA names (e.g. 'Silty Clay', 'Sandy Loam')
    - Lowercase variations

    Returns:
        USDA texture name suitable for USDA_TEXTURE_FACTORS lookup, or None
    """
    if not soil_texture:
        return None

    # 1. Try German VDLUFA → USDA mapping
    usda = VDLUFA_TO_USDA_TEXTURE.get(soil_texture)
    if usda:
        return usda

    # 2. Try direct lookup in factors dict (covers 'Silty Clay', 'Sandy Loam', etc.)
    if soil_texture in USDA_TEXTURE_FACTORS:
        return soil_texture

    # 3. Map NextFarming uppercase format → USDA via inline table
    NEXTFARMING_TO_USDA = {
        "SAND": "Sand",
        "LOAMY_SAND": "Loamy Sand",
        "SLIGHTLY_LOAMY_SAND": "Loamy Sand",
        "VERY_LOAMY_SAND": "Loamy Sand",
        "SANDY_LOAM": "Sandy Loam",
        "SILTY_LOAM": "Silt Loam",
        "LOAM": "Loam",
        "SILT": "Silt",
        "SANDY_CLAY_LOAM": "Sandy Clay Loam",
        "CLAYEY_LOAM": "Clay Loam",
        "SLIGHTLY_CLAYEY_LOAM": "Clay Loam",
        "SILTY_CLAY_LOAM": "Silty Clay Loam",
        "LOAMY_CLAY": "Clay Loam",
        "SANDY_CLAY": "Sandy Clay",
        "SILTY_CLAY": "Silty Clay",
        "CLAY": "Clay",
        "BOG": None,          # Organic, no factor defined
        "HALF_BOG_SOIL": None,
    }
    mapped = NEXTFARMING_TO_USDA.get(soil_texture.upper())
    if mapped is not None:
        return mapped

    # 4. Case-insensitive fallback
    lower = soil_texture.lower()
    for key in USDA_TEXTURE_FACTORS:
        if key.lower() == lower:
            return key

    return None


def calculate_caco3_loss(precipitation_mm: float, soil_texture: str, ph: float, method: str = "VDLUFA") -> Optional[dict]:
    """
    Calculate CaCO3 loss per hectare per year from natural leaching.

    NEW SIMPLIFIED FORMULA:
    CaCO3 Loss (kg/ha/year) = (Rainfall / 1000) × Soil_texture_factor × (pH - 4.0)

    Where:
    - Rainfall = Annual precipitation in mm
    - Soil_texture_factor = Leaching factor from USDA texture classification (150-400)
    - pH = Soil pH value

    Args:
        precipitation_mm: Annual precipitation in mm
        soil_texture: Soil texture name (USDA, VDLUFA, or NextFarming API format)
        ph: Soil pH value
        method: Calculation method ("VDLUFA" or "CEC") - determines texture mapping

    Returns:
        Dictionary containing:
            - caco3_loss: CaCO3 loss in kg/ha/year
            - texture_factor: Soil texture leaching factor used
            - ph_factor: pH adjustment factor (pH - 4.0)
        Or None if texture not found

    Example:
        >>> calculate_caco3_loss(800, "Loam", 6.5, "CEC")
        {'caco3_loss': 500.0, 'texture_factor': 250, 'ph_factor': 2.5}
    """
    try:
        # Normalize any texture format to USDA and look up factor
        usda_texture = _normalize_texture_to_usda(soil_texture)
        texture_factor = USDA_TEXTURE_FACTORS.get(usda_texture) if usda_texture else None

        if texture_factor is None:
            logger.warning(f"Unknown soil texture for CaCO3 loss calculation ({method} method): {soil_texture}")
            return None

        # Calculate pH factor (pH relative to baseline of 4.0)
        ph_factor = max(0.0, ph - 4.0)  # Ensure non-negative

        if ph_factor <= 0:
            logger.warning(f"pH {ph} is at or below baseline 4.0 - no CaCO3 loss calculated")
            return {
                'caco3_loss': 0.0,
                'texture_factor': texture_factor,
                'ph_factor': ph_factor
            }

        # Calculate CaCO3 loss using simplified formula
        # Formula: (Rainfall / 1000) × Texture_factor × (pH - 4.0)
        caco3_loss = (precipitation_mm / 1000.0) * texture_factor * ph_factor

        logger.info(f"Calculated CaCO3 loss ({method}): {caco3_loss:.1f} kg/ha/year "
                   f"(P={precipitation_mm}mm, texture={soil_texture}, factor={texture_factor}, pH={ph})")

        return {
            'caco3_loss': round(caco3_loss, 1),
            'texture_factor': texture_factor,
            'ph_factor': round(ph_factor, 2)
        }

    except Exception as e:
        logger.error(f"Failed to calculate CaCO3 loss: {e}")
        return None


# DEPRECATED FUNCTIONS - Kept for backward compatibility
# Will be removed in future version

def get_bicarbonate_factor(ph: float) -> float:
    """
    DEPRECATED: Old bicarbonate factor calculation.

    This function is deprecated and will be removed in a future version.
    The new CaCO3 loss calculation uses a simpler formula.
    """
    logger.warning("get_bicarbonate_factor is deprecated and will be removed")
    a = 0.002304
    b = 5.792337
    bicarb_factor = a * (ph ** b)
    return max(5.0, min(500.0, bicarb_factor))


def calculate_drainage_coefficient(clay_percent: float) -> float:
    """
    DEPRECATED: Old drainage coefficient calculation.

    This function is deprecated and will be removed in a future version.
    The new CaCO3 loss calculation uses a simpler formula.
    """
    logger.warning("calculate_drainage_coefficient is deprecated and will be removed")
    return 0.6 - (0.005 * clay_percent)
