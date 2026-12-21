/**
 * Adds clickable reviewer profiles and avatars to the demo sheet (columns E "profile URL" and F "photo URL").
 * Source: Google Maps reviews tab of Landver Law, read 2026-12-21 (public contributor links and public avatars).
 * "A Google User" has a default avatar and no real profile - left empty on purpose (the widget shows an initial letter).
 * Run seedProfiles() once; no new deployment needed (doGet already returns both columns).
 */
function seedProfiles() {
  var P = {
    'Alpaka': ['115343502760000639524', 'a-/ALV-UjUvkdZ1t-xSRqUNpKiDEvRXWTb1Z511OW0gv7NJusHmRM3RUHM'],
    'Daxen Thorne': ['109853268052933270940', 'a-/ALV-UjUwYq3D4g4GjIDAEZ0bWjaal1dba3_fNRnWPb-3TpVeqLmLXg'],
    'PARUL TRIPATHI': ['102675046959748695714', 'a/ACg8ocLdNKC2JeCnDHL-gQ8lE7PnrMOjA0LjO-BZ8fyk_HQ3wHKaSg'],
    'Jarmil Hrubý': ['108112581347584222428', 'a-/ALV-UjWyuq3QPP78Q2AR9wcUafluIikTJuiCf5_x_JVTRj0ZSwegVu0'],
    'Bhaskar Kalita': ['116587423113996113406', 'a/ACg8ocJooliQb1AOuZvb8TDzNgtRzBkxBFnuVvhFxkOc9ROl1le0Ew'],
    'Nureet Cohen': ['100250608118481741255', 'a-/ALV-UjVjzHbZPTzjsb-zUAI4Ov2htjh-mwcU2JWOYtoZqkYK8A9L2Qrs'],
    'Elizabeth Buzzini': ['105756762671973556583', 'a-/ALV-UjWLZsoa0UvEI2BakxG2z2J6Xyd65JEISxrN5K6kdC6bVXWxoVw'],
    'Richard Stewart': ['110450145553655384335', 'a-/ALV-UjX64umVEEoIlxTU605VIQT14CfdXBkkwj6n5hEEhuYxhwW6ipc']
  };
  var sh = SpreadsheetApp.openById(PropertiesService.getScriptProperties().getProperty('SHEET_ID')).getSheetByName('Reviews');
  var rows = sh.getDataRange().getValues(), n = 0;
  for (var i = 1; i < rows.length; i++) {
    var p = P[String(rows[i][0])];
    if (!p) continue;
    sh.getRange(i + 1, 5, 1, 2).setValues([[
      'https://www.google.com/maps/contrib/' + p[0] + '/reviews?hl=en',
      'https://lh3.googleusercontent.com/' + p[1] + '=s96-c'
    ]]);
    n++;
  }
  console.log('Profiles added for ' + n + ' reviews');
}
