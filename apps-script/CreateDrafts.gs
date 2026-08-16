/**
 * amethyst outreach — creates Gmail DRAFTS from a sheet. Never sends.
 *
 * Why drafts and not sends. Cold email to real small businesses should have a
 * person as its last step: you read it, you notice the merge field that came
 * out wrong, you decide. A script that sends is a script that sends the
 * mistake 37 times before anyone looks.
 *
 * Why Apps Script rather than the Gmail API from Python. It runs as YOU, under
 * your own Google account, with no OAuth client to register, no client secret
 * to store, and no service account that outlives the task. The permission it
 * asks for is the permission it uses.
 *
 * SETUP
 *   1. Import output/outreach.csv into a Google Sheet (File > Import).
 *      Row 1 must be the header: to, company, first_name, subject, body_html,
 *      body_text, fit_score
 *   2. Extensions > Apps Script, paste this file, Save.
 *   3. Run `createDrafts`. Google will ask you to authorise Gmail access —
 *      that is this script asking on your behalf, once.
 *   4. Read the drafts in Gmail. Send the ones you want, by hand.
 *
 * The daily cap is deliberate. A consumer Gmail account that suddenly emits 40
 * near-identical messages to strangers is the exact shape of a compromised
 * account, and Google treats it that way. Fifteen a day, warmest first, keeps
 * the account healthy and gives you a reason to read each one.
 */

var SENDER_NAME = 'Your Name';   // shown as the From display name
var DAILY_CAP = 15;          // drafts created per run
var SHEET_NAME = '';         // blank = the active sheet

function createDrafts() {
  var sheet = SHEET_NAME ? SpreadsheetApp.getActive().getSheetByName(SHEET_NAME)
                         : SpreadsheetApp.getActiveSheet();
  var rows = sheet.getDataRange().getValues();
  var head = rows.shift().map(function (h) { return String(h).trim().toLowerCase(); });

  var col = {};
  head.forEach(function (h, i) { col[h] = i; });
  ['to', 'subject', 'body_html'].forEach(function (need) {
    if (col[need] === undefined) {
      throw new Error('missing column: ' + need + ' (header row must match outreach.csv)');
    }
  });

  // a "drafted" column stops a second run from duplicating what already exists
  var doneCol = col['drafted'];
  if (doneCol === undefined) {
    doneCol = head.length;
    sheet.getRange(1, doneCol + 1).setValue('drafted');
  }

  var made = 0, skipped = 0;
  for (var i = 0; i < rows.length && made < DAILY_CAP; i++) {
    var r = rows[i];
    var to = String(r[col['to']] || '').trim();
    if (!to || String(r[doneCol] || '').trim()) { skipped++; continue; }
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(to)) { skipped++; continue; }

    GmailApp.createDraft(to, String(r[col['subject']] || ''),
      String(r[col['body_text']] || ''),          // plain-text alternative
      { htmlBody: String(r[col['body_html']] || ''),
        name: SENDER_NAME });

    sheet.getRange(i + 2, doneCol + 1).setValue(new Date());
    made++;
    Utilities.sleep(400);                          // unhurried; nothing here is urgent
  }

  SpreadsheetApp.getActive().toast(
    made + ' drafts created, ' + skipped + ' skipped. Nothing was sent.',
    'amethyst', 10);
}

/** Read one before you make forty. Creates a single draft to yourself. */
function draftOneToMyself() {
  var sheet = SpreadsheetApp.getActiveSheet();
  var rows = sheet.getDataRange().getValues();
  var head = rows.shift().map(function (h) { return String(h).trim().toLowerCase(); });
  var col = {}; head.forEach(function (h, i) { col[h] = i; });
  var r = rows[0];
  GmailApp.createDraft(Session.getActiveUser().getEmail(),
    '[TEST] ' + r[col['subject']],
    String(r[col['body_text']] || ''),
    { htmlBody: String(r[col['body_html']] || ''), name: SENDER_NAME });
  SpreadsheetApp.getActive().toast('Test draft created, addressed to you.', 'amethyst', 8);
}
