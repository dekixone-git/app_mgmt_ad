(function () {
  "use strict";

  var groupList = document.getElementById("group-list");
  var groupError = document.getElementById("group-error");
  var searchInput = document.getElementById("search-input");
  var resultHint = document.getElementById("result-hint");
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
  var mustChangeInput = document.getElementById("must-change");
  var toggleBtn = document.getElementById("toggle-disabled");

  var selectedUser = null;
  var selectedGroup = null;
  var searchSeq = 0;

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

  function appendStatusBadge(cell, user) {
    var badge = document.createElement("span");
    if (user.disabled) {
      badge.className = "badge badge-disabled";
      badge.textContent = "disabled";
    } else {
      badge.className = "badge badge-active";
      badge.textContent = "active";
    }
    cell.appendChild(badge);
  }

  function appendMustChangeBadge(cell, user) {
    if (user.must_change_pwd) {
      var badge = document.createElement("span");
      badge.className = "badge badge-warn";
      badge.textContent = "must_change_pwd";
      cell.appendChild(badge);
    } else {
      cell.textContent = "-";
    }
  }

  function renderGroups(groups) {
    groupList.textContent = "";
    setText(groupError, "");
    if (!Array.isArray(groups) || groups.length === 0) {
      var empty = document.createElement("span");
      empty.className = "muted";
      empty.textContent = "Group tidak ditemukan";
      groupList.appendChild(empty);
      return;
    }
    groups.forEach(function (group) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "group-button";
      button.textContent = group.name || "";
      button.dataset.dn = group.dn || "";
      button.addEventListener("click", function () {
        selectGroup(group, button);
      });
      groupList.appendChild(button);
    });
  }

  function loadGroups() {
    setText(groupError, "");
    fetch("/api/groups", {
      credentials: "same-origin"
    }).then(function (resp) {
      if (redirectIfUnauthorized(resp)) {
        return;
      }
      if (!resp.ok) {
        return errorMessage(resp).then(function (message) {
          setText(groupError, message);
        });
      }
      return resp.json().then(renderGroups);
    }).catch(function () {
      setText(groupError, "Gagal memuat daftar group");
    });
  }

  function selectGroup(group, button) {
    clearTimeout(searchTimer);
    searchTimer = null;
    selectedGroup = group;
    selectedUser = null;
    actionPanel.classList.add("hidden");
    var buttons = groupList.querySelectorAll("button.group-button");
    Array.prototype.forEach.call(buttons, function (b) {
      b.classList.remove("selected");
    });
    if (button) {
      button.classList.add("selected");
    }
    searchInput.disabled = false;
    searchInput.placeholder = "Ketik nama atau NIP di " + (group.name || "") + "...";
    searchInput.value = "";
    setText(searchError, "");
    usersBody.textContent = "";
    searchUsers();
    searchInput.focus();
  }

  function renderUsers(users) {
    usersBody.textContent = "";
    if (!Array.isArray(users) || users.length === 0) {
      var emptyRow = document.createElement("tr");
      var emptyCell = document.createElement("td");
      emptyCell.colSpan = 4;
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
      samCell.dataset.label = "NIP";
      samCell.textContent = user.sam || "-";
      var nameCell = document.createElement("td");
      nameCell.dataset.label = "NAMA";
      nameCell.textContent = user.display_name || "-";
      var statusCell = document.createElement("td");
      statusCell.dataset.label = "Status";
      appendStatusBadge(statusCell, user);
      var pwdCell = document.createElement("td");
      pwdCell.dataset.label = "Must Change Password";
      appendMustChangeBadge(pwdCell, user);

      row.appendChild(samCell);
      row.appendChild(nameCell);
      row.appendChild(statusCell);
      row.appendChild(pwdCell);
      row.addEventListener("click", function () {
        selectUser(user, row);
      });
      usersBody.appendChild(row);
    });
  }

  function selectUser(user, row) {
    selectedUser = user;
    actionPanel.classList.remove("hidden");
    setText(selectedName, user.display_name || "-");
    setText(selectedDn, user.dn || "");
    setText(actionError, "");
    setText(actionSuccess, "");
    newPassword.value = "";
    confirmPassword.value = "";
    mustChangeInput.checked = true;
    toggleBtn.textContent = user.disabled ? "Enable Akun" : "Disable Akun";

    var rows = usersBody.querySelectorAll("tr.user-row");
    Array.prototype.forEach.call(rows, function (r) {
      r.classList.remove("selected");
    });
    if (row) {
      row.classList.add("selected");
    }
    if (window.innerWidth <= 960 && actionPanel.scrollIntoView) {
      actionPanel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  function searchUsers() {
    if (!selectedGroup) {
      return;
    }
    var q = searchInput.value.trim();
    var seq = ++searchSeq;
    setText(searchError, "");
    setText(resultHint, "Memuat user...");
    var url = "/api/users?group=" + encodeURIComponent(selectedGroup.dn) +
      "&q=" + encodeURIComponent(q);
    fetch(url, {
      credentials: "same-origin"
    }).then(function (resp) {
      if (redirectIfUnauthorized(resp)) {
        return;
      }
      if (!resp.ok) {
        return errorMessage(resp).then(function (message) {
          if (seq !== searchSeq) {
            return;
          }
          setText(searchError, message);
          setText(resultHint, "Gagal memuat user.");
        });
      }
      return resp.json().then(function (users) {
        if (seq !== searchSeq) {
          return;
        }
        renderUsers(users);
        var count = Array.isArray(users) ? users.length : 0;
        var suffix = q ? ' untuk "' + q + '"' : "";
        setText(resultHint, count + " user ditemukan di " +
          (selectedGroup.name || "") + suffix + ".");
      });
    }).catch(function () {
      if (seq !== searchSeq) {
        return;
      }
      setText(searchError, "Gagal menghubungi server");
      setText(resultHint, "Gagal memuat user.");
    });
  }

  function submitReset(dn, password, mustChange) {
    setText(actionError, "");
    setText(actionSuccess, "");
    fetch("/api/users/reset-password", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dn: dn, password: password, must_change: mustChange })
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
      return resp.json().then(function (data) {
        newPassword.value = "";
        confirmPassword.value = "";
        if (selectedUser && selectedUser.dn === dn) {
          selectedUser.must_change_pwd = mustChange;
          updateUserRow(selectedUser);
        }
        var message = mustChange
          ? "Password berhasil di-reset. User wajib mengganti password saat login pertama."
          : "Password berhasil di-reset. Password baru langsung berlaku sebagai password default.";
        if (data && data.cleared_password_never_expires) {
          message += " Pengaturan \"Password never expires\" dinonaktifkan agar user wajib ganti password.";
        }
        showActionSuccess(message);
      });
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
      var pwdCell = row.children[3];
      statusCell.textContent = "";
      pwdCell.textContent = "";
      appendStatusBadge(statusCell, user);
      appendMustChangeBadge(pwdCell, user);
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
    submitReset(selectedUser.dn, password, mustChangeInput.checked);
  });

  toggleBtn.addEventListener("click", function () {
    if (selectedUser) {
      toggleDisabled(selectedUser);
    }
  });

  loadGroups();
})();
