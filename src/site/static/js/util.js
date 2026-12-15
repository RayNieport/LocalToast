/*
 * Minimal XHR JSON helper (shared by the editor and bulk import pages).
 * ES5 only: iOS 9 has no fetch.
 *
 * body: FormData, string, or null. contentType: e.g. 'application/json';
 * pass null for FormData (the browser sets the multipart boundary itself).
 * callback(err, data): err is non-null on transport/JSON failures.
 */
function xhrRequest(method, url, body, contentType, callback) {
    var xhr = new XMLHttpRequest();
    xhr.open(method, url, true);
    if (contentType) {
        xhr.setRequestHeader('Content-Type', contentType);
    }
    xhr.onreadystatechange = function () {
        if (xhr.readyState !== 4) return;
        if (xhr.status === 200) {
            try {
                callback(null, JSON.parse(xhr.responseText));
            } catch (e) {
                callback(e, null);
            }
        } else {
            callback(new Error('Status ' + xhr.status), null);
        }
    };
    xhr.send(body);
}