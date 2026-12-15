/*******************************************************
 * Tessellatum — Temporal Sentinel-1 Flood Mapping
 * GEE reference implementation of the supplied
 * Sentinel-1 VH + Hydrography90m CTI/TWI-adaptive method.
 *
 * Configure AOI and temporal window below. No city or
 * event dates are hard-coded.
 *******************************************************/

// 0. USER CONFIGURATION
// Draw/import an AOI in the Code Editor, or replace this
// with an ee.Geometry of your choice.
var AOI = geometry;

var START = '2024-04-18';       // inclusive
var END_EXCLUSIVE = '2024-05-11'; // exclusive; include through 10 May

var POLARISATION = 'VH';
var ORBIT_PASS = 'ASCENDING';  // 'ASCENDING', 'DESCENDING', or null
var SELECTION_MODE = 'latest'; // 'latest' or 'median'
var MIN_AREA_M2 = 500;

var BACKSCATTER_THRESHOLD_DB = -12.2;
var TWI_THRESHOLD = 11;
var HIGH_TWI_THRESHOLD_ADJUSTMENT_DB = 0.8;

// High TWI is intended to make detection more permissive.
// Because the test is backscatter < threshold, add the
// adjustment (e.g. -12.2 + 0.8 = -11.4), not subtract it.
var EXCLUDE_FOREST = true;
var EXCLUDE_JRC_PERMANENT_WATER = true;

// ESA WorldCover class 80 is permanent water bodies, not
// a dedicated river layer. Keep add-back disabled by default.
var ADD_WORLDCOVER_WATER_BODIES = false;

var MORPHOLOGY_RADIUS_PIXELS = 2;
var EXPORT_FOLDER = 'earth_api';
var EXPORT_PREFIX = 'flood_mapping';

// 1. VALIDATE INPUTS
var startDate = ee.Date(START);
var endDate = ee.Date(END_EXCLUSIVE);
var dateValid = endDate.millis().gt(startDate.millis());
print('AOI', AOI);
print('Requested temporal window (end exclusive)', START, END_EXCLUSIVE);

// 2. SENTINEL-1 GRD
var s1Collection = ee.ImageCollection('COPERNICUS/S1_GRD')
  .filterBounds(AOI)
  .filterDate(startDate, endDate)
  .filter(ee.Filter.eq('instrumentMode', 'IW'))
  .filter(ee.Filter.listContains('transmitterReceiverPolarisation', POLARISATION))
  .filter(ee.Filter.eq('resolution_meters', 10));

if (ORBIT_PASS !== null) {
  s1Collection = s1Collection.filter(
    ee.Filter.eq('orbitProperties_pass', ORBIT_PASS)
  );
}

s1Collection = s1Collection.select(POLARISATION);
print('Sentinel-1 scene count', s1Collection.size());

var ordered = s1Collection.sort('system:time_start', false);
var latest = ee.Image(ordered.first()).clip(AOI);

// Median mode provides a temporal summary over the requested window.
// Latest mode preserves the supplied script's latest-scene behaviour.
var radar = ee.Image(ee.Algorithms.If(
  SELECTION_MODE === 'median',
  s1Collection.median(),
  latest
)).clip(AOI);

var selectedDate = ee.Date(latest.get('system:time_start'));
print('Latest available scene date in requested window', selectedDate);

// 3. LAND-COVER / PERMANENT-WATER EXCLUSIONS
var worldCover = ee.Image('ESA/WorldCover/v200/2021').select('Map');
var forestMask = worldCover.eq(10);
var worldCoverWaterBodies = worldCover.eq(80);

var jrcOccurrence = ee.Image('JRC/GSW1_4/GlobalSurfaceWater')
  .select('occurrence');
var permanentWaterMask = jrcOccurrence.gte(100);

var excluded = ee.Image(0);
if (EXCLUDE_FOREST) excluded = excluded.or(forestMask);
if (EXCLUDE_JRC_PERMANENT_WATER) excluded = excluded.or(permanentWaterMask);
var eligibleMask = excluded.not();

// 4. HYDROGRAPHY90M CTI / TWI
var ctiCollection = ee.ImageCollection(
  'projects/sat-io/open-datasets/HYDROGRAPHY90/flow_index/cti'
);
print('Hydrography90m CTI collection size', ctiCollection.size());

var ctiRaw = ctiCollection.mosaic().select([0]).clip(AOI);
var TWI = ctiRaw.multiply(1e-8)
  .rename('TWI')
  .resample('bilinear')
  .clip(AOI);

print('CTI raw band', ctiRaw.bandNames());
print('TWI sample statistics', TWI.reduceRegion({
  reducer: ee.Reducer.minMax(),
  geometry: AOI,
  scale: 90,
  maxPixels: 1e8,
  bestEffort: true
}));

var highTWI = TWI.gte(TWI_THRESHOLD);

// 5. FIXED AND TWI-ADAPTIVE THRESHOLDS
var fixedThreshold = ee.Image.constant(BACKSCATTER_THRESHOLD_DB);
var adaptiveThreshold = fixedThreshold.where(
  highTWI,
  BACKSCATTER_THRESHOLD_DB + HIGH_TWI_THRESHOLD_ADJUSTMENT_DB
);

var eligibleRadar = radar.updateMask(eligibleMask);
var waterFixed = eligibleRadar.lt(fixedThreshold).rename('water');
var waterAdaptive = eligibleRadar.lt(adaptiveThreshold).rename('water');

if (ADD_WORLDCOVER_WATER_BODIES) {
  waterFixed = waterFixed.or(worldCoverWaterBodies);
  waterAdaptive = waterAdaptive.or(worldCoverWaterBodies);
}

// 6. MORPHOLOGICAL CLEANING
function cleanWater(image) {
  return image
    .focal_min(MORPHOLOGY_RADIUS_PIXELS, 'square', 'pixels', 1)
    .focal_max(MORPHOLOGY_RADIUS_PIXELS, 'square', 'pixels', 1)
    .selfMask()
    .rename('water');
}

var fixedClean = cleanWater(waterFixed);
var adaptiveClean = cleanWater(waterAdaptive);

// 7. VECTORISE AND MEASURE GEOMETRY AREA
function toPolygons(binaryImage, modelName) {
  var vectors = binaryImage.unmask(0).toByte().reduceToVectors({
    geometry: AOI,
    scale: 10,
    maxPixels: 1e8,
    bestEffort: true,
    eightConnected: false,
    geometryType: 'polygon',
    labelProperty: 'water',
    reducer: ee.Reducer.countEvery()
  });

  return vectors.map(function(feature) {
    var area = feature.geometry().area(1);
    return feature.set({
      area_m2: area,
      model: modelName,
      start_date: START,
      end_date_exclusive: END_EXCLUSIVE,
      selection_mode: SELECTION_MODE,
      polarisation: POLARISATION,
      orbit_pass: ORBIT_PASS,
      backscatter_threshold_db: BACKSCATTER_THRESHOLD_DB,
      twi_threshold: TWI_THRESHOLD,
      high_twi_adjustment_db: HIGH_TWI_THRESHOLD_ADJUSTMENT_DB,
      latest_scene_date: selectedDate.format('YYYY-MM-dd')
    });
  }).filter(ee.Filter.gte('area_m2', MIN_AREA_M2));
}

var fixedPolygons = toPolygons(fixedClean, 'fixed_threshold');
var adaptivePolygons = toPolygons(adaptiveClean, 'twi_adaptive');

print('Fixed-threshold polygon count', fixedPolygons.size());
print('TWI-adaptive polygon count', adaptivePolygons.size());

var fixedArea = ee.Number(fixedPolygons.aggregate_sum('area_m2'));
var adaptiveArea = ee.Number(adaptivePolygons.aggregate_sum('area_m2'));
print('Fixed-threshold mapped area (m²)', fixedArea);
print('TWI-adaptive mapped area (m²)', adaptiveArea);
print('Area difference, adaptive minus fixed (m²)', adaptiveArea.subtract(fixedArea));

// 8. MAP LAYERS
Map.centerObject(AOI, 10);
Map.addLayer(radar, {
  min: -25, max: 0,
  palette: ['000033', '0055ff', 'ffffff']
}, 'Sentinel-1 ' + POLARISATION + ' selected image', false);

Map.addLayer(TWI, {
  min: 5, max: 15,
  palette: ['ffffcc', 'c2e699', '78c679', '31a354', '006837']
}, 'Hydrography90m CTI / TWI', false);

Map.addLayer(highTWI.selfMask(), {palette: ['ff9900']}, 'High-TWI areas', false);
Map.addLayer(fixedClean, {palette: ['00c2ff']}, 'Fixed-threshold water', false);
Map.addLayer(adaptiveClean, {palette: ['0066ff']}, 'TWI-adaptive water', true, 0.75);
Map.addLayer(fixedPolygons, {color: '00c2ff'}, 'Fixed-threshold polygons', false);
Map.addLayer(adaptivePolygons, {color: '0b5394'}, 'TWI-adaptive polygons', true);

// 9. EXPORT BOTH MODELS FOR LIKE-FOR-LIKE COMPARISON
Export.table.toDrive({
  collection: fixedPolygons,
  description: EXPORT_PREFIX + '_fixed_' + START.replace(/-/g, '') + '_' + END_EXCLUSIVE.replace(/-/g, ''),
  folder: EXPORT_FOLDER,
  fileFormat: 'GeoJSON'
});

Export.table.toDrive({
  collection: adaptivePolygons,
  description: EXPORT_PREFIX + '_twi_adaptive_' + START.replace(/-/g, '') + '_' + END_EXCLUSIVE.replace(/-/g, ''),
  folder: EXPORT_FOLDER,
  fileFormat: 'GeoJSON'
});
