"use strict";
/* Test only (test_bd_contact_page.py, #1174): loaded after the contact page's scripts, it notes what the
 * page hands the confirm box, the step editor and the transcript, in the element "spy". */
(function () {
  var said = [];
  function note(what) {
    said.push(what);
    document.getElementById("spy").textContent = JSON.stringify(said);
  }
  window.BD.dialog = function (o) { note({ dialog: o.text }); return Promise.resolve(false); };
  window.BDCall.stepEditor = function (_el, o) { note({ editor: o.promisedLabel }); };
  window.BDTranscribe.run = function (o) { note({ transcribe: o.name }); return Promise.resolve(null); };
})();
