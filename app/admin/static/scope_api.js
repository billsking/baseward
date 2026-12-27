function checkJson(response) {
  return response
    .json()
    .catch(function () {
      return {};
    })
    .then(function (data) {
      if (!response.ok) {
        var message =
          (data && data.error && data.error.message) ||
          "HTTP " + response.status;
        throw new Error(message);
      }
      return data;
    });
}

function requestJson(url, options) {
  var settings = options || {};
  settings.headers = Object.assign(
    { Accept: "application/json" },
    settings.headers || {}
  );
  return fetch(url, settings).then(checkJson);
}

export { requestJson };
