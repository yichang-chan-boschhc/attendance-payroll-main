const notice = document.querySelector("#notice");
const employeeForm = document.querySelector("#employee-form");
const attendanceForm = document.querySelector("#attendance-form");
const attendanceMonth = document.querySelector("#attendance-month");
const payrollMonth = document.querySelector("#payroll-month");
let employees = [];
let attendanceRecords = [];
let noticeTimer;

function currentMonth() {
  const date = new Date();
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`;
}

function currentDate() {
  const date = new Date();
  return `${currentMonth()}-${String(date.getDate()).padStart(2, "0")}`;
}

function showNotice(message, isError) {
  notice.textContent = message;
  notice.classList.toggle("error", Boolean(isError));
  notice.classList.add("visible");
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => notice.classList.remove("visible"), 4500);
}

async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "操作失敗，請稍後再試");
  return data;
}

function formData(form) {
  return Object.fromEntries(new FormData(form).entries());
}

function money(value) {
  return Number(value || 0).toLocaleString("zh-TW", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  });
}

function cell(row, value, className) {
  const td = document.createElement("td");
  td.textContent = value == null ? "" : value;
  if (className) td.className = className;
  row.appendChild(td);
  return td;
}

function actionButton(label, className, handler) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.textContent = label;
  button.addEventListener("click", handler);
  return button;
}

async function loadEmployees() {
  employees = await request("/api/employees");
  renderEmployees();
  renderEmployeeOptions();
}

function renderEmployeeOptions(selectedId) {
  const select = attendanceForm.elements.employee_id;
  const active = employees.filter(
    (employee) => employee.active || String(employee.id) === String(selectedId)
  );
  select.replaceChildren();
  active.forEach((employee) => {
    const option = document.createElement("option");
    option.value = employee.id;
    option.textContent = `${employee.employee_no} ${employee.name}`;
    if (String(employee.id) === String(selectedId)) option.selected = true;
    select.appendChild(option);
  });
  select.disabled = active.length === 0;
  document.querySelector("#attendance-submit").disabled = active.length === 0;
}

function renderEmployees() {
  const body = document.querySelector("#employee-rows");
  body.replaceChildren();
  document.querySelector("#employee-empty").classList.toggle("hidden", employees.length > 0);
  employees.forEach((employee) => {
    const row = document.createElement("tr");
    if (!employee.active) row.className = "inactive";
    cell(row, employee.employee_no);
    cell(row, employee.name);
    cell(row, money(employee.hourly_rate));
    cell(row, employee.active ? "在職" : "已停用");
    const actions = document.createElement("td");
    actions.className = "actions";
    actions.append(
      actionButton("編輯", "button button-small button-secondary", () => editEmployee(employee)),
      actionButton(
        employee.active ? "停用" : "啟用",
        "button button-small button-secondary",
        () => toggleEmployee(employee)
      )
    );
    row.appendChild(actions);
    body.appendChild(row);
  });
}

function editEmployee(employee) {
  employeeForm.elements.id.value = employee.id;
  employeeForm.elements.employee_no.value = employee.employee_no;
  employeeForm.elements.name.value = employee.name;
  employeeForm.elements.hourly_rate.value = employee.hourly_rate;
  document.querySelector("#employee-submit").textContent = "儲存修改";
  document.querySelector("#employee-cancel").classList.remove("hidden");
  employeeForm.scrollIntoView({ behavior: "smooth", block: "center" });
}

function resetEmployeeForm() {
  employeeForm.reset();
  employeeForm.elements.id.value = "";
  document.querySelector("#employee-submit").textContent = "新增員工";
  document.querySelector("#employee-cancel").classList.add("hidden");
}

async function toggleEmployee(employee) {
  try {
    await request(`/api/employees/${employee.id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...employee, active: !employee.active })
    });
    await loadEmployees();
    showNotice(employee.active ? "員工已停用。" : "員工已啟用。");
  } catch (error) {
    showNotice(error.message, true);
  }
}

function renderAttendance() {
  const body = document.querySelector("#attendance-rows");
  body.replaceChildren();
  document.querySelector("#attendance-empty").classList.toggle("hidden", attendanceRecords.length > 0);
  attendanceRecords.forEach((record) => {
    const row = document.createElement("tr");
    cell(row, record.work_date);
    cell(row, `${record.employee_no} ${record.name}`);
    cell(row, record.regular_hours);
    cell(row, record.overtime_hours);
    cell(row, money(record.allowance), "money");
    cell(row, money(record.deduction), "money");
    cell(row, record.notes);
    const actions = document.createElement("td");
    actions.className = "actions";
    actions.append(
      actionButton("編輯", "button button-small button-secondary", () => editAttendance(record)),
      actionButton("刪除", "button button-small button-danger", () => deleteAttendance(record))
    );
    row.appendChild(actions);
    body.appendChild(row);
  });
}

function editAttendance(record) {
  attendanceForm.elements.id.value = record.id;
  attendanceForm.elements.employee_id.value = record.employee_id;
  attendanceForm.elements.work_date.value = record.work_date;
  attendanceForm.elements.regular_hours.value = record.regular_hours;
  attendanceForm.elements.overtime_hours.value = record.overtime_hours;
  attendanceForm.elements.allowance.value = record.allowance;
  attendanceForm.elements.deduction.value = record.deduction;
  attendanceForm.elements.notes.value = record.notes;
  document.querySelector("#attendance-submit").textContent = "儲存修改";
  document.querySelector("#attendance-cancel").classList.remove("hidden");
  attendanceForm.scrollIntoView({ behavior: "smooth", block: "center" });
}

function resetAttendanceForm() {
  attendanceForm.reset();
  attendanceForm.elements.id.value = "";
  attendanceForm.elements.work_date.value = currentDate();
  attendanceForm.elements.regular_hours.value = "8";
  attendanceForm.elements.overtime_hours.value = "0";
  attendanceForm.elements.allowance.value = "0";
  attendanceForm.elements.deduction.value = "0";
  document.querySelector("#attendance-submit").textContent = "新增出勤";
  document.querySelector("#attendance-cancel").classList.add("hidden");
  renderEmployeeOptions();
}

async function loadAttendance() {
  attendanceRecords = await request(`/api/attendance?month=${encodeURIComponent(attendanceMonth.value)}`);
  renderAttendance();
}

async function deleteAttendance(record) {
  if (!window.confirm(`確定刪除 ${record.work_date} ${record.name} 的出勤紀錄？`)) return;
  try {
    await request(`/api/attendance/${record.id}`, { method: "DELETE" });
    await Promise.all([loadAttendance(), loadPayroll()]);
    showNotice("出勤紀錄已刪除。");
  } catch (error) {
    showNotice(error.message, true);
  }
}

async function loadPayroll() {
  const payroll = await request(`/api/payroll?month=${encodeURIComponent(payrollMonth.value)}`);
  const body = document.querySelector("#payroll-rows");
  body.replaceChildren();
  document.querySelector("#payroll-empty").classList.toggle("hidden", payroll.rows.length > 0);
  payroll.rows.forEach((item) => {
    const row = document.createElement("tr");
    cell(row, item.employee_no);
    cell(row, item.name);
    cell(row, item.work_days);
    cell(row, item.regular_hours);
    cell(row, item.overtime_hours);
    cell(row, money(item.base_pay), "money");
    cell(row, money(item.overtime_pay), "money");
    cell(row, money(item.allowance), "money");
    cell(row, money(item.deduction), "money");
    cell(row, money(item.total_pay), "money total-cell");
    body.appendChild(row);
  });
  document.querySelector("#overtime-multiplier").value = payroll.overtime_multiplier;
}

async function loadSettings() {
  const settings = await request("/api/settings");
  document.querySelector("#overtime-multiplier").value = settings.overtime_multiplier;
}

employeeForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const values = formData(employeeForm);
  const id = values.id;
  const payload = {
    employee_no: values.employee_no.trim(),
    name: values.name.trim(),
    hourly_rate: Number(values.hourly_rate),
    active: id ? Boolean(employees.find((employee) => String(employee.id) === id).active) : true
  };
  try {
    await request(id ? `/api/employees/${id}` : "/api/employees", {
      method: id ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    resetEmployeeForm();
    await Promise.all([loadEmployees(), loadPayroll()]);
    showNotice(id ? "員工資料已更新。" : "員工已新增。");
  } catch (error) {
    showNotice(error.message, true);
  }
});

attendanceForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const values = formData(attendanceForm);
  const id = values.id;
  const payload = {
    employee_id: Number(values.employee_id),
    work_date: values.work_date,
    regular_hours: Number(values.regular_hours),
    overtime_hours: Number(values.overtime_hours),
    allowance: Number(values.allowance),
    deduction: Number(values.deduction),
    notes: values.notes.trim()
  };
  try {
    await request(id ? `/api/attendance/${id}` : "/api/attendance", {
      method: id ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    resetAttendanceForm();
    await Promise.all([loadAttendance(), loadPayroll()]);
    showNotice(id ? "出勤紀錄已更新。" : "出勤紀錄已新增。");
  } catch (error) {
    showNotice(error.message, true);
  }
});

document.querySelector("#settings-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const multiplier = Number(document.querySelector("#overtime-multiplier").value);
  try {
    await request("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ overtime_multiplier: multiplier })
    });
    await loadPayroll();
    showNotice("加班倍率已儲存並套用。");
  } catch (error) {
    showNotice(error.message, true);
  }
});

document.querySelector("#employee-cancel").addEventListener("click", resetEmployeeForm);
document.querySelector("#attendance-cancel").addEventListener("click", resetAttendanceForm);
attendanceMonth.addEventListener("change", () => {
  loadAttendance().catch((error) => showNotice(error.message, true));
});
payrollMonth.addEventListener("change", () => {
  loadPayroll().catch((error) => showNotice(error.message, true));
});

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".tab, .panel").forEach((element) => element.classList.remove("active"));
    tab.classList.add("active");
    document.querySelector(`#${tab.dataset.panel}`).classList.add("active");
  });
});

document.querySelector("#logout-button").addEventListener("click", async () => {
  try {
    await request("/api/logout", { method: "POST" });
    window.location.replace("/login");
  } catch (error) {
    showNotice(error.message, true);
  }
});

attendanceMonth.value = currentMonth();
payrollMonth.value = currentMonth();
resetAttendanceForm();
Promise.all([request("/api/auth"), loadEmployees(), loadAttendance(), loadPayroll(), loadSettings()])
  .then(([auth]) => {
    if (auth.auth_enabled) document.querySelector("#logout-button").classList.remove("hidden");
  })
  .catch((error) => showNotice(error.message, true));
