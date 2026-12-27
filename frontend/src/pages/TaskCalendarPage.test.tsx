import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createMemoryRouter, RouterProvider } from "react-router-dom";

import * as authApi from "@/api/auth";
import * as departmentsApi from "@/api/departments";
import * as organizationsApi from "@/api/organizations";
import * as tasksApi from "@/api/tasks";
import { AuthProvider } from "@/contexts/AuthContext";
import { OrganizationProvider } from "@/contexts/OrganizationContext";
import { TaskCalendarPage } from "@/pages/TaskCalendarPage";
import type { MembershipPublic, OrganizationPublic } from "@/types/organization";
import type { TaskPublic } from "@/types/task";
import type { UserPublic } from "@/types/user";

const USER: UserPublic = { id: "u1", name: "Ada", email: "ada@example.com", status: "active", created_at: "now" };
const ORG: OrganizationPublic = {
  id: "org-1",
  name: "Acme Inc",
  slug: "acme-inc",
  logo: null,
  email: null,
  phone: null,
  address: null,
  currency: "USD",
  timezone: "UTC",
  date_format: null,
  created_at: "now",
};

function membership(role: MembershipPublic["role"]): MembershipPublic {
  return { organization: ORG, role, status: "active", joined_at: "now" };
}

function task(overrides: Partial<TaskPublic>): TaskPublic {
  return {
    id: "t1",
    organization_id: "org-1",
    title: "Write report",
    description: null,
    status: "to_do",
    priority: "medium",
    creator_membership_id: "m1",
    assignee_membership_id: null,
    department_id: null,
    start_date: null,
    due_date: null,
    estimated_hours: null,
    actual_hours: null,
    created_at: "now",
    ...overrides,
  };
}

// Groups tasks into calendar days the way the API does (all shown).
function calendarOf(tasks: TaskPublic[]): tasksApi.TaskCalendarDay[] {
  const byDay = new Map<string, TaskPublic[]>();
  for (const t of tasks) byDay.set(t.due_date!, [...(byDay.get(t.due_date!) ?? []), t]);
  return [...byDay.entries()].map(([date, list]) => ({ date, total: list.length, tasks: list }));
}

function isoOfDay(dayOfMonth: number): string {
  const d = new Date();
  d.setDate(dayOfMonth);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter([{ path: "/tasks/calendar", element: <TaskCalendarPage /> }], {
    initialEntries: ["/tasks/calendar"],
  });

  render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <OrganizationProvider>
          <RouterProvider router={router} />
        </OrganizationProvider>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

function mockAuthenticated(role: MembershipPublic["role"] = "owner") {
  vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
  vi.spyOn(organizationsApi, "listOrganizations").mockResolvedValue([membership(role)]);
}

describe("TaskCalendarPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    sessionStorage.clear();
    localStorage.clear();
  });

  it("places a task on the day matching its due date", async () => {
    mockAuthenticated("owner");
    const dueDate = new Date();
    dueDate.setDate(15);
    // Local date components, not `.toISOString()` (which converts to
    // UTC first) - matching exactly how the page itself now computes
    // a grid cell's own iso date, so this assertion is meaningful
    // regardless of the machine's own timezone running the suite.
    const isoDueDate = `${dueDate.getFullYear()}-${String(dueDate.getMonth() + 1).padStart(2, "0")}-${String(dueDate.getDate()).padStart(2, "0")}`;
    vi.spyOn(tasksApi, "getTaskCalendar").mockResolvedValue(calendarOf([task({ title: "Quarterly report", due_date: isoDueDate })]));

    renderPage();

    expect(await screen.findByText("Quarterly report")).toBeInTheDocument();
  });

  it("navigates to the next month and refetches with the new range", async () => {
    mockAuthenticated("owner");
    const listSpy = vi.spyOn(tasksApi, "getTaskCalendar").mockResolvedValue(calendarOf([]));
    const user = userEvent.setup();

    renderPage();
    await waitFor(() => expect(listSpy).toHaveBeenCalledTimes(1));

    await user.click(screen.getByRole("button", { name: "Next" }));

    await waitFor(() => expect(listSpy).toHaveBeenCalledTimes(2));
    const firstFrom = listSpy.mock.calls[0][1];
    const secondFrom = listSpy.mock.calls[1][1];
    expect(secondFrom).not.toBe(firstFrom);
  });

  it("creates a task for the clicked day via the dialog", async () => {
    mockAuthenticated("owner");
    sessionStorage.setItem("flowdesk:csrf_token", "csrf-abc");
    vi.spyOn(tasksApi, "getTaskCalendar").mockResolvedValue(calendarOf([]));
    vi.spyOn(departmentsApi, "listDepartments").mockResolvedValue([]);
    const createSpy = vi.spyOn(tasksApi, "createTask").mockResolvedValue(task({}));
    const user = userEvent.setup();

    renderPage();
    const fifteenth = new Date();
    fifteenth.setDate(15);
    const iso = fifteenth.toISOString().slice(0, 10);

    const addButton = await screen.findByRole("button", { name: `Add a task for ${iso}` });
    await user.click(addButton);

    expect(await screen.findByRole("heading", { name: `New task for ${iso}` })).toBeInTheDocument();
    await user.type(screen.getByLabelText("Title"), "Call the customer back");
    await user.click(screen.getByRole("button", { name: "Create task" }));

    await waitFor(() =>
      expect(createSpy).toHaveBeenCalledWith(
        "org-1",
        expect.objectContaining({ title: "Call the customer back", due_date: iso }),
        "csrf-abc",
      ),
    );
  });

  it("edits a task in place when its chip is clicked", async () => {
    mockAuthenticated("owner");
    sessionStorage.setItem("flowdesk:csrf_token", "csrf-abc");
    const due = new Date();
    due.setDate(10);
    const iso = `${due.getFullYear()}-${String(due.getMonth() + 1).padStart(2, "0")}-10`;
    vi.spyOn(tasksApi, "getTaskCalendar").mockResolvedValue(calendarOf([task({ id: "t9", title: "Quarterly report", due_date: iso })]));
    vi.spyOn(departmentsApi, "listDepartments").mockResolvedValue([]);
    const updateSpy = vi.spyOn(tasksApi, "updateTask").mockResolvedValue(task({}));
    const user = userEvent.setup();

    renderPage();
    await user.click(await screen.findByRole("button", { name: "Quarterly report" }));

    expect(await screen.findByRole("heading", { name: "Edit task" })).toBeInTheDocument();
    const title = screen.getByLabelText("Title");
    await user.clear(title);
    await user.type(title, "Quarterly report v2");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() =>
      expect(updateSpy).toHaveBeenCalledWith(
        "org-1",
        "t9",
        expect.objectContaining({ title: "Quarterly report v2", due_date: iso }),
        "csrf-abc",
      ),
    );
  });

  it("cancels a task from the calendar dialog", async () => {
    mockAuthenticated("owner");
    sessionStorage.setItem("flowdesk:csrf_token", "csrf-abc");
    const due = new Date();
    due.setDate(12);
    const iso = `${due.getFullYear()}-${String(due.getMonth() + 1).padStart(2, "0")}-12`;
    vi.spyOn(tasksApi, "getTaskCalendar").mockResolvedValue(calendarOf([task({ id: "t7", title: "Old errand", due_date: iso })]));
    vi.spyOn(departmentsApi, "listDepartments").mockResolvedValue([]);
    const statusSpy = vi.spyOn(tasksApi, "updateTaskStatus").mockResolvedValue(task({ status: "cancelled" }));
    const user = userEvent.setup();

    renderPage();
    await user.click(await screen.findByRole("button", { name: "Old errand" }));
    await user.click(await screen.findByRole("button", { name: "Cancel task" }));

    await waitFor(() => expect(statusSpy).toHaveBeenCalledWith("org-1", "t7", "cancelled", "csrf-abc"));
  });

  it("permanently deletes a task from the calendar dialog after confirming", async () => {
    mockAuthenticated("owner");
    sessionStorage.setItem("flowdesk:csrf_token", "csrf-abc");
    const due = new Date();
    due.setDate(9);
    const iso = `${due.getFullYear()}-${String(due.getMonth() + 1).padStart(2, "0")}-09`;
    vi.spyOn(tasksApi, "getTaskCalendar").mockResolvedValue(calendarOf([task({ id: "t5", title: "Wrong entry", due_date: iso })]));
    vi.spyOn(departmentsApi, "listDepartments").mockResolvedValue([]);
    const deleteSpy = vi.spyOn(tasksApi, "deleteTask").mockResolvedValue(null);
    const user = userEvent.setup();

    renderPage();
    await user.click(await screen.findByRole("button", { name: "Wrong entry" }));
    await user.click(await screen.findByRole("button", { name: "Delete" }));
    expect(deleteSpy).not.toHaveBeenCalled();
    await user.click(await screen.findByRole("button", { name: "Delete task" }));

    await waitFor(() => expect(deleteSpy).toHaveBeenCalledWith("org-1", "t5", "csrf-abc"));
  });

  it("shows an agenda list instead of in-cell names on a phone", async () => {
    mockAuthenticated("owner");
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: query === "(max-width: 639px)",
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
    const due = new Date();
    due.setDate(11);
    const iso = `${due.getFullYear()}-${String(due.getMonth() + 1).padStart(2, "0")}-11`;
    vi.spyOn(tasksApi, "getTaskCalendar").mockResolvedValue(calendarOf([task({ id: "t11", title: "Phone agenda task", due_date: iso })]));
    vi.spyOn(departmentsApi, "listDepartments").mockResolvedValue([]);
    const user = userEvent.setup();

    renderPage();

    const agenda = await screen.findByRole("region", { name: /Tasks in/ });
    expect(within(agenda).getByRole("button", { name: /Phone agenda task/ })).toBeInTheDocument();
    // Exactly one control per task: the grid shows dots, not a second button.
    expect(screen.getAllByRole("button", { name: /Phone agenda task/ })).toHaveLength(1);
    await user.click(within(agenda).getByRole("button", { name: /Phone agenda task/ }));
    expect(await screen.findByRole("heading", { name: "Edit task" })).toBeInTheDocument();
    vi.unstubAllGlobals();
  });

  it("lets an employee move their task forward but not edit or add", async () => {
    mockAuthenticated("employee");
    sessionStorage.setItem("flowdesk:csrf_token", "csrf-abc");
    const due = new Date();
    due.setDate(8);
    const iso = `${due.getFullYear()}-${String(due.getMonth() + 1).padStart(2, "0")}-08`;
    vi.spyOn(tasksApi, "getTaskCalendar").mockResolvedValue(calendarOf([task({ id: "t3", title: "My errand", due_date: iso })]));
    const statusSpy = vi.spyOn(tasksApi, "updateTaskStatus").mockResolvedValue(task({ status: "in_progress" }));
    const user = userEvent.setup();

    renderPage();
    await user.click(await screen.findByRole("button", { name: "My errand" }));

    expect(screen.queryByRole("button", { name: /Add a task for/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel task" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "In Progress" }));

    await waitFor(() => expect(statusSpy).toHaveBeenCalledWith("org-1", "t3", "in_progress", "csrf-abc"));
  });
  it("says how many tasks a busy day hides and lists them all on request (F-02)", async () => {
    mockAuthenticated("owner");
    const iso = isoOfDay(15);
    const preview = [1, 2, 3].map((n) => task({ id: `p${n}`, title: `Preview task ${n}`, due_date: iso }));
    vi.spyOn(tasksApi, "getTaskCalendar").mockResolvedValue([{ date: iso, total: 150, tasks: preview }]);
    const listSpy = vi.spyOn(tasksApi, "listTasks").mockImplementation(async (_org, filters) => {
      const page = filters?.page ?? 1;
      const tasks = Array.from({ length: 50 }, (_, i) =>
        task({ id: `d${page}-${i}`, title: `Day task ${(page - 1) * 50 + i + 1}`, due_date: iso }),
      );
      return { tasks, meta: { page, per_page: 50, total: 150, total_pages: 3 } };
    });
    const user = userEvent.setup();

    renderPage();

    expect(await screen.findByText("Preview task 1")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: `Show all 150 tasks due ${iso}` }));

    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("Day task 1")).toBeInTheDocument();
    expect(within(dialog).getByText("150 tasks, showing 50")).toBeInTheDocument();
    expect(listSpy).toHaveBeenCalledWith("org-1", expect.objectContaining({ dueDateFrom: iso, dueDateTo: iso, page: 1 }));

    await user.click(within(dialog).getByRole("button", { name: "Show more" }));
    expect(await within(dialog).findByText("Day task 100")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Show more" }));
    expect(await within(dialog).findByText("Day task 150")).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
    expect(within(dialog).getByText("150 tasks")).toBeInTheDocument();
  });

  it("shows no +more link when every task of the day is already shown (F-02)", async () => {
    mockAuthenticated("owner");
    const iso = isoOfDay(10);
    vi.spyOn(tasksApi, "getTaskCalendar").mockResolvedValue([
      { date: iso, total: 2, tasks: [task({ id: "a", title: "A", due_date: iso }), task({ id: "b", title: "B", due_date: iso })] },
    ]);

    renderPage();

    expect(await screen.findByText("A")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Show all/ })).not.toBeInTheDocument();
  });
});
