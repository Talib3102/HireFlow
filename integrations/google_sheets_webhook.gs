/**
 * Google Sheets Webhook Receiver for HireFlow AI
 *
 * Setup (2 minutes, free):
 * 1. Create a Google Sheet with two tabs: "Leads" and "Candidates".
 * 2. Open Extensions -> Apps Script, paste this code, and Save.
 * 3. Click Deploy -> New deployment -> Web app -> Execute as: Me -> Who has access: Anyone.
 * 4. Copy the Web app URL and paste it into HireFlow AI -> Settings -> Default Webhook URL (or .env).
 */

function sanitizeCell(val) {
  var s = val === null || val === undefined ? "" : String(val);
  if (s && /^[=+\-@\t\r]/.test(s)) {
    return "'" + s; // Prevent Google Sheets formula injection
  }
  return s;
}

function doPost(e) {
  try {
    var body = JSON.parse(e.postData.contents);
    var event = body.event || "";
    var data = body.data || {};
    var ss = SpreadsheetApp.getActiveSpreadsheet();

    if (event === "lead_qualified") {
      var leadSheet = ss.getSheetByName("Leads") || ss.insertSheet("Leads");
      if (leadSheet.getLastRow() === 0) {
        leadSheet.appendRow([
          "Timestamp", "ID", "Name", "Company", "Need", "Volume",
          "Budget", "Timeline", "Email", "Phone", "Score", "Tier", "Next Action"
        ]);
      }
      leadSheet.appendRow([
        new Date().toISOString(),
        sanitizeCell(data.id),
        sanitizeCell(data.name),
        sanitizeCell(data.company),
        sanitizeCell(data.role_or_service_needed),
        sanitizeCell(data.team_size_or_hiring_volume),
        sanitizeCell(data.budget),
        sanitizeCell(data.timeline),
        sanitizeCell(data.contact_email),
        sanitizeCell(data.contact_phone),
        sanitizeCell(data.lead_score),
        sanitizeCell(data.lead_tier),
        sanitizeCell(data.next_action)
      ]);
    } else if (event === "resume_screened") {
      var candSheet = ss.getSheetByName("Candidates") || ss.insertSheet("Candidates");
      if (candSheet.getLastRow() === 0) {
        candSheet.appendRow([
          "Timestamp", "ID", "Job Title", "Candidate", "Email", "Phone",
          "Match Score", "Decision", "Matched Skills", "Missing Skills", "Red Flags"
        ]);
      }
      candSheet.appendRow([
        new Date().toISOString(),
        sanitizeCell(data.id),
        sanitizeCell(data.job_title),
        sanitizeCell(data.candidate_name),
        sanitizeCell(data.email),
        sanitizeCell(data.phone),
        sanitizeCell(data.match_score),
        sanitizeCell(data.decision),
        sanitizeCell((data.matched_skills || []).join("; ")),
        sanitizeCell((data.missing_skills || []).join("; ")),
        sanitizeCell((data.red_flags || []).join("; "))
      ]);
    }

    return ContentService
      .createTextOutput(JSON.stringify({ ok: true, event: event, record_id: data.id }))
      .setMimeType(ContentService.MimeType.JSON);
  } catch (err) {
    return ContentService
      .createTextOutput(JSON.stringify({ ok: false, error: String(err) }))
      .setMimeType(ContentService.MimeType.JSON);
  }
}
