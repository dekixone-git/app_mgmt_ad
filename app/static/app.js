(function () {
  "use strict";

  var searchInput = document.getElementById("search-input");
  var usersBody = document.getElementById("users-body");
  var searchError = document.getElementById("search-error");
  var actionPanel = document.getElementById("action-panel");
  var selectedName = document.getElementById("selected-name");
  var selectedDn = document.getElementById("selected-dn");
  var actionError = document.getElementById("action-error");
  var actionSuccess = document.getElementById("action-success");
  var resetForm = document.getElementById("reset-form");
  var newPassword = document.getElementById("new-password");
  var confirmPassword = document.getElementById("confirm-password");
  var toggleBtn = document.getElementById("toggle-disabled");

  var selectedUser = null;

  function redirectIfUnauthorized(resp) {
    if (resp.status === 401) {
      window.location.href = "/login/ad";
      return true;
    }
    return false;
  }

  function errorMessage(resp) {
    return resp.json().then(function (data) {
      return (data && data.error) || "Terjadi kesalahan";
    }).catch(function () {
      return "Terjadi kesalahan";
    });
  }

  function setText(el, text) {
    if (el) {
      el.textContent = text || "";
    }
  }

  function showActionError(message) {
    setText(actionError, message);
    setText(actionSuccess, "");
  }

  function showActionSuccess(message) {
    setText(actionSuccess, message);
    setText(actionError, "");
  }

  function appendBadges(cell, user) {
    if (user.disabled) {
      var disabledBadge = document.createElement("span");
      disabledBadge.className = "badge badge-disabled";
      disabledBadge.textContent = "disabled";
      cell.appendChild(disabledBadge);
    }
    if (user.must_change_pwd) {
      var pwdBadge = document.createElement("span");
      pwdBadge.className = "badge badge-warn";
      pwdBadge.textContent = "must_change_pwd";
      cell.appendChild(pwdBadge);
    }
  }

  function renderUsers(users) {
    usersBody.textContent = "";
    if (!Array.isArray(users) || users.length === 0) {
      var emptyRow = document.createElement("tr");
      var emptyCell = document.createElement("td");
      emptyCell.colSpan = 3;
      emptyCell.className = "muted";
      emptyCell.textContent = "Tidak ada user ditemukan";
      emptyRow.appendChild(emptyCell);
      usersBody.appendChild(emptyRow);
      return;
    }
    users.forEach(function (user) {
      var row = document.createElement("tr");
      row.className = "user-row";
      row.dataset.dn = user.dn || "";

      var samCell = document.createElement("td");
      samCell.textContent = user.sam || "";
      var nameCell = document.createElement("td");
      nameCell.textContent = user.display_name || "";
      var statusCell = document.createElement("td");
      appendBadges(statusCell, user);

      row.appendChild(samCell);
      row.appendChild(nameCell);
      row.appendChild(statusCell);
      row.addEventListener("click", function () {
        selectUser(user, row);
      });
      usersBody.appendChild(row);
    });
  }

  function selectUser(user, row) {
    selectedUser = user;
    actionPanel.classList.remove("hidden");
    setText(selectedName, user.display_name || user.sam || "");
    setText(selectedDn, user.dn || "");
    setText(actionError, "");
    setText(actionSuccess, "");
    newPassword.value = "";
    confirmPassword.value = "";
    toggleBtn.textContent = user.disabled ? "Enable Akun" : "Disable Akun";

    var rows = usersBody.querySelectorAll("tr.user-row");
    Array.prototype.forEach.call(rows, function (r) {
      r.classList.remove("selected");
    });
    if (row) {
      row.classList.add("selected");
    }
  }

  function searchUsers() {
    var q = searchInput.value.trim();
    setText(searchError, "");
    fetch("/api/users?q=" + encodeURIComponent(q), {
      credentials: "same-origin"
    }).then(function (resp) {
      if (redirectIfUnauthorized(resp)) {
        return;
      }
      if (!resp.ok) {
        return errorMessage(resp).then(function (message) {
          setText(searchError, message);
        });
      }
      return resp.json().then(renderUsers);
    }).catch(function () {
      setText(searchError, "Gagal menghubungi server");
    });
  }

  function submitReset(dn, password) {
    setText(actionError, "");
    setText(actionSuccess, "");
    fetch("/api/users/reset-password", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dn: dn, password: password })
    }).then(function (resp) {
      if (redirectIfUnauthorized(resp)) {
        return;
      }
      if (resp.status === 400) {
        return errorMessage(resp).then(showActionError);
      }
      if (!resp.ok) {
        showActionError("Terjadi kesalahan");
        return;
      }
      newPassword.value = "";
      confirmPassword.value = "";
      if (selectedUser && selectedUser.dn === dn) {
        selectedUser.must_change_pwd = true;
        updateUserRow(selectedUser);
      }
      showActionSuccess("Password berhasil di-reset");
    }).catch(function () {
      showActionError("Gagal menghubungi server");
    });
  }

  function updateUserRow(user) {
    var rows = usersBody.querySelectorAll("tr.user-row");
    Array.prototype.forEach.call(rows, function (row) {
      if (row.dataset.dn !== (user.dn || "")) {
        return;
      }
      var statusCell = row.children[2];
      statusCell.textContent = "";
      appendBadges(statusCell, user);
    });
  }

  function toggleDisabled(user) {
    var newValue = !user.disabled;
    setText(actionError, "");
    setText(actionSuccess, "");
    fetch("/api/users/set-disabled", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dn: user.dn, disabled: newValue })
    }).then(function (resp) {
      if (redirectIfUnauthorized(resp)) {
        return;
      }
      if (resp.status === 400) {
        return errorMessage(resp).then(showActionError);
      }
      if (!resp.ok) {
        showActionError("Terjadi kesalahan");
        return;
      }
      user.disabled = newValue;
      toggleBtn.textContent = newValue ? "Enable Akun" : "Disable Akun";
      updateUserRow(user);
      showActionSuccess(newValue ? "Akun dinonaktifkan" : "Akun diaktifkan");
    }).catch(function () {
      showActionError("Gagal menghubungi server");
    });
  }

  var searchTimer = null;
  searchInput.addEventListener("input", function () {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(searchUsers, 250);
  });

  resetForm.addEventListener("submit", function (event) {
    event.preventDefault();
    if (!selectedUser) {
      return;
    }
    var password = newPassword.value;
    var confirm = confirmPassword.value;
    if (!password) {
      showActionError("Password baru wajib diisi");
      return;
    }
    if (password !== confirm) {
      showActionError("Konfirmasi password tidak cocok");
      return;
    }
    submitReset(selectedUser.dn, password);
  });

  toggleBtn.addEventListener("click", function () {
    if (selectedUser) {
      toggleDisabled(selectedUser);
    }
  });
})();
