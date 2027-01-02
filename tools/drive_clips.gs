/**
 * Lists the videos in your Drive folder "Target1st Clips" for the Clips tab.
 * Setup (once): script.google.com (signed in to the Drive account) > New project > paste this > change PASSWORD >
 * Deploy > New deployment > Web app > Execute as: Me, Who has access: Anyone > copy the /exec link into the page.
 * It also turns on "anyone with the link can view" for those videos, so the GitHub build can download them.
 */
const PASSWORD = 'CHANGE-ME';
const FOLDER = 'Target1st Clips';

function doGet(e) {
  if (PASSWORD === 'CHANGE-ME' || !e || e.parameter.key !== PASSWORD) return out({error: 'Wrong password (or it is still CHANGE-ME in the script).'});
  const found = DriveApp.getFoldersByName(FOLDER);
  if (!found.hasNext()) { DriveApp.createFolder(FOLDER); return out({files: []}); }
  const it = found.next().getFiles(), files = [];
  while (it.hasNext()) {
    const f = it.next();
    if (String(f.getMimeType()).indexOf('video/') !== 0) continue;
    if (f.getSharingAccess() !== DriveApp.Access.ANYONE_WITH_LINK) f.setSharing(DriveApp.Access.ANYONE_WITH_LINK, DriveApp.Permission.VIEW);
    files.push({id: f.getId(), name: f.getName(), mb: Math.round(f.getSize() / 1e5) / 10, t: f.getDateCreated().getTime()});
  }
  files.sort((a, b) => b.t - a.t);
  return out({files: files});
}

function out(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }
