/**
 * Google Reviews widget - DEMO data source for Landver Law: a Google Sheet instead of the Places API.
 * Returns the same JSON as Code.gs, so виджет_Landver_T123.html works with either file unchanged.
 *
 * Sheet layout (created automatically by createTemplate()):
 *   tab "Info"     A = key, B = value:  rating, count, name, category, address, phone, phoneIntl
 *   tab "Reviews"  A name | B rating (1-5) | C when ("2 weeks ago") | D text | E profile URL (optional) | F photo URL (optional) | G show (leave empty or "yes"; "no" hides the row)
 *
 * SETUP (once):
 *   1. script.google.com -> New project -> paste this file.
 *   2. Run createTemplate() (allow access). Open the URL from the log (View -> Logs / Execution log), fill in the sheet.
 *   3. Deploy -> New deployment -> Web app -> Execute as: Me, Who has access: Anyone. Copy the /exec URL into CFG.endpoint.
 * Changes in the sheet reach the widget within about a minute (server cache) - plus the visitor's browser cache
 * (CFG.cacheMinutes in the widget; open the page in a new private window to see the change at once).
 *
 * The final version should use Code.gs (Google Places API / Business Profile API) so rating, count and reviews
 * come from Google automatically instead of being typed in by hand.
 */

var CACHE_SECONDS = 60;

function doGet() {
  try {
    var cache = CacheService.getScriptCache();
    var hit = cache.get('data');
    if (hit) return out_(hit);
    var ss = SpreadsheetApp.openById(PropertiesService.getScriptProperties().getProperty('SHEET_ID'));

    var info = {};
    ss.getSheetByName('Info').getDataRange().getValues().forEach(function (r) {
      if (r[0]) info[String(r[0]).trim()] = r[1];
    });

    var reviews = [];
    var rows = ss.getSheetByName('Reviews').getDataRange().getValues();
    for (var i = 1; i < rows.length; i++) {
      var r = rows[i];
      var show = String(r[6] || '').trim().toLowerCase();
      if (!r[0] || !r[3] || show === 'no') continue;
      reviews.push({ name: String(r[0]), rating: Number(r[1]) || 0, when: String(r[2] || ''), text: String(r[3]),
                     profile: String(r[4] || ''), photo: String(r[5] || '') });
    }

    var data = {
      rating: Number(info.rating) || 0, count: Number(info.count) || 0,
      name: String(info.name || ''), category: String(info.category || ''), address: String(info.address || ''),
      phone: String(info.phone || ''), phoneIntl: String(info.phoneIntl || ''),
      hours: null, photos: [], reviews: reviews
    };
    var text = JSON.stringify(data);
    try { cache.put('data', text, CACHE_SECONDS); } catch (e) {}
    return out_(text);
  } catch (err) {
    console.error(err);
    return out_('{}');   // empty answer: the widget stays hidden
  }
}

function out_(text) {
  return ContentService.createTextOutput(text).setMimeType(ContentService.MimeType.JSON);
}

/** Run once: creates the sheet with both tabs and remembers its id. */
function createTemplate() {
  var ss = SpreadsheetApp.create('Landver Law - Google reviews widget (data)');
  var info = ss.getActiveSheet().setName('Info');
  info.getRange(1, 1, 8, 2).setValues([
    ['key', 'value'],
    ['rating', 4.9],
    ['count', 0],
    ['name', 'Landver Law - Personal Injury Attorneys'],
    ['category', 'Personal injury attorney'],
    ['address', ''],
    ['phone', ''],
    ['phoneIntl', '']
  ]);
  info.getRange('D1').setValue('Fill in rating and count exactly as shown on the Google Business Profile. Empty address/phone = row not shown.');
  var rev = ss.insertSheet('Reviews');
  rev.getRange(1, 1, 1, 7).setValues([['name', 'rating', 'when', 'text', 'profile URL (optional)', 'photo URL (optional)', 'show (yes/no)']]);
  rev.setFrozenRows(1);
  PropertiesService.getScriptProperties().setProperty('SHEET_ID', ss.getId());
  console.log('Sheet created: ' + ss.getUrl());
}
