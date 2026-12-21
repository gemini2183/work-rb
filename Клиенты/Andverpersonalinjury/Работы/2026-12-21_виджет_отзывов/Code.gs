/**
 * Google Reviews widget - server part for Landver Law (Google Apps Script Web App).
 * Returns JSON for the widget in виджет_Landver_T123.html:
 *   { rating, count, name, category, address, phone, phoneIntl, hours, photos[], reviews[] }
 *   ?map=1  -> { map: "data:image/png;base64,..." }  (only if showMap:true in the widget)
 *
 * Source: Google Places API (New), Place Details. Places API returns at most 5 reviews
 * (the ones Google considers most relevant) - this is a limit of the API, not of the script.
 *
 * SETUP (once, in the Apps Script editor: Project Settings -> Script properties):
 *   PLACES_API_KEY  - Google Cloud API key with "Places API (New)" enabled (and "Maps Static API" if the map is used).
 *                     Restrict the key to these APIs. The key lives ONLY here, never in the widget code.
 *   PLACE_ID        - Place ID of the Landver Law Google Business Profile.
 * DEPLOY: Deploy -> New deployment -> Web app -> Execute as: Me -> Who has access: Anyone.
 *         The /exec URL goes into CFG.endpoint of the widget.
 * After changing the code: Deploy -> Manage deployments -> edit -> New version (the URL stays the same).
 */

var CACHE_SECONDS = 6 * 3600;   // one Google request per 6 hours, no matter how many visitors
var MAX_PHOTOS = 3;

function doGet(e) {
  var wantMap = e && e.parameter && e.parameter.map;
  try {
    var data = getData_();
    return json_(wantMap ? { map: data.map || getMap_(data) } : stripMap_(data));
  } catch (err) {
    console.error(err);
    return json_({});   // empty answer: the widget stays hidden instead of showing a broken window
  }
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

function stripMap_(d) {
  var c = {}; for (var k in d) if (k !== 'map' && k !== '_loc') c[k] = d[k];
  return c;
}

function prop_(k) {
  var v = PropertiesService.getScriptProperties().getProperty(k);
  if (!v) throw new Error('Script property ' + k + ' is not set');
  return v;
}

function getData_() {
  var cache = CacheService.getScriptCache();
  var hit = cache.get('data');
  if (hit) return JSON.parse(hit);

  var key = prop_('PLACES_API_KEY'), id = prop_('PLACE_ID');
  var fields = ['rating', 'userRatingCount', 'displayName', 'primaryTypeDisplayName', 'formattedAddress',
    'nationalPhoneNumber', 'internationalPhoneNumber', 'regularOpeningHours', 'photos', 'reviews', 'location'].join(',');
  var r = UrlFetchApp.fetch('https://places.googleapis.com/v1/places/' + encodeURIComponent(id) + '?languageCode=en', {
    headers: { 'X-Goog-Api-Key': key, 'X-Goog-FieldMask': fields }, muteHttpExceptions: true
  });
  if (r.getResponseCode() !== 200) throw new Error('Places API ' + r.getResponseCode() + ': ' + r.getContentText().slice(0, 300));
  var p = JSON.parse(r.getContentText());

  var photos = (p.photos || []).slice(0, MAX_PHOTOS).map(function (ph) {
    try {
      var m = UrlFetchApp.fetch('https://places.googleapis.com/v1/' + ph.name + '/media?maxWidthPx=800&skipHttpRedirect=true&key=' + key,
        { muteHttpExceptions: true });
      if (m.getResponseCode() !== 200) return null;
      var a = (ph.authorAttributions && ph.authorAttributions[0]) || {};
      return { url: JSON.parse(m.getContentText()).photoUri, author: a.displayName || '', authorUri: a.uri || '' };
    } catch (e) { return null; }
  }).filter(function (x) { return x && x.url; });

  var reviews = (p.reviews || []).map(function (v) {
    var a = v.authorAttribution || {};
    return {
      name: a.displayName || '', rating: v.rating || 0, when: v.relativePublishTimeDescription || '',
      photo: a.photoUri || '', profile: a.uri || '',
      text: (v.originalText && v.originalText.text) || (v.text && v.text.text) || ''
    };
  });

  var hours = p.regularOpeningHours || null;
  var out = {
    rating: p.rating || 0, count: p.userRatingCount || 0,
    name: (p.displayName && p.displayName.text) || '',
    category: (p.primaryTypeDisplayName && p.primaryTypeDisplayName.text) || '',
    address: p.formattedAddress || '',
    phone: p.nationalPhoneNumber || '', phoneIntl: p.internationalPhoneNumber || '',
    hours: hours ? { periods: hours.periods || [], weekdayDescriptions: hours.weekdayDescriptions || [] } : null,
    photos: photos, reviews: reviews,
    _loc: p.location || null
  };
  try { cache.put('data', JSON.stringify(out), CACHE_SECONDS); } catch (e) {}   // cache limit is 100 KB per value
  return out;
}

// Optional map image (Maps Static API). Fetched only when the widget asks for ?map=1.
function getMap_(d) {
  if (!d._loc) return '';
  var cache = CacheService.getScriptCache();
  var hit = cache.get('map'); if (hit) return hit;
  var ll = d._loc.latitude + ',' + d._loc.longitude;
  var r = UrlFetchApp.fetch('https://maps.googleapis.com/maps/api/staticmap?center=' + ll + '&zoom=15&size=640x400&scale=2' +
    '&markers=color:red%7C' + ll + '&key=' + prop_('PLACES_API_KEY'), { muteHttpExceptions: true });
  if (r.getResponseCode() !== 200) return '';
  var uri = 'data:image/png;base64,' + Utilities.base64Encode(r.getContent());
  try { cache.put('map', uri, CACHE_SECONDS); } catch (e) {}   // may exceed the cache limit - then it is just not cached
  return uri;
}

/** Manual test from the editor: run it and read the log (View -> Logs). */
function testRun() {
  var d = stripMap_(getData_());
  console.log(JSON.stringify({ rating: d.rating, count: d.count, name: d.name, phone: d.phone, reviews: d.reviews.length, photos: d.photos.length }));
}
