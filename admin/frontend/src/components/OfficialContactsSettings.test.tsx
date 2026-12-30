import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { getOfficialContacts, resetOfficialContacts, saveOfficialContacts, type OfficialContactCatalog } from "../services/api";
import OfficialContactsSettings from "./OfficialContactsSettings";

vi.mock("../services/api", async () => ({
  ...await vi.importActual("../services/api"),
  getOfficialContacts: vi.fn(),
  saveOfficialContacts: vi.fn(),
  resetOfficialContacts: vi.fn(),
}));

const catalog: OfficialContactCatalog = {
  version: "2026-11-20",
  revision: 0,
  source: "packaged",
  contacts: [{
    label: "113 保護專線", aliases: ["保護專線", "113"], phone: "113", extension: null,
    source_url: "https://dep.mohw.gov.tw/DOPs/fp-1183-6499-105.html", checked_at: "2026-11-20",
  }],
};

beforeEach(() => {
  vi.mocked(getOfficialContacts).mockReset().mockResolvedValue(catalog);
  vi.mocked(saveOfficialContacts).mockReset().mockImplementation(async (_token, contacts, revision) => ({
    ...catalog, contacts, revision: revision + 1, source: "firestore", version: "2026-12-29",
  }));
  vi.mocked(resetOfficialContacts).mockReset();
});

describe("OfficialContactsSettings", () => {
  it("adds a number and saves the whole list with the loaded revision", async () => {
    render(<OfficialContactsSettings csrfToken="csrf" />);
    expect(await screen.findByDisplayValue("113 保護專線")).toBeVisible();
    expect(screen.getByRole("button", { name: "已同步" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "還原內建電話表" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "新增電話" }));
    const added = within(screen.getByRole("group", { name: "第 2 筆" }));
    fireEvent.change(added.getByLabelText("機關或專線名稱"), { target: { value: "測試市社會局" } });
    fireEvent.change(added.getByLabelText("電話（例如 113 或 08-7320415）"), { target: { value: " 02-12345678 " } });
    fireEvent.change(added.getByLabelText("分機（可留空）"), { target: { value: "123" } });
    fireEvent.change(added.getByLabelText(/其他稱呼/), { target: { value: "測試社會局，社會局" } });
    fireEvent.click(screen.getByRole("button", { name: "儲存電話表" }));

    await waitFor(() => expect(saveOfficialContacts).toHaveBeenCalledOnce());
    const [, contacts, revision] = vi.mocked(saveOfficialContacts).mock.calls[0];
    expect(revision).toBe(0);
    expect(contacts[1]).toMatchObject({ label: "測試市社會局", phone: "02-12345678", extension: "123", aliases: ["測試社會局", "社會局"] });
    expect(await screen.findByText(/已儲存官方電話表/)).toBeVisible();
    expect(screen.getByRole("button", { name: "還原內建電話表" })).toBeEnabled();
  });

  it("keeps the draft and shows the error when saving fails", async () => {
    vi.mocked(saveOfficialContacts).mockRejectedValue(new Error("Contact 1: phone must look like 113 or 08-7320415"));
    render(<OfficialContactsSettings csrfToken="csrf" />);
    const phone = await screen.findByDisplayValue("113");
    fireEvent.change(phone, { target: { value: "abc" } });
    fireEvent.click(screen.getByRole("button", { name: "儲存電話表" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("phone must look like");
    expect(screen.getByDisplayValue("abc")).toBeVisible();
  });

  it("is back in sync after adding and then deleting an entry", async () => {
    render(<OfficialContactsSettings csrfToken="csrf" />);
    await screen.findByDisplayValue("113 保護專線");
    fireEvent.click(screen.getByRole("button", { name: "新增電話" }));
    expect(screen.getByRole("button", { name: "儲存電話表" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "刪除第 2 筆" }));
    expect(screen.getByRole("button", { name: "已同步" })).toBeDisabled();
    expect(screen.queryByText("有尚未儲存的變更")).toBeNull();
  });

  it("asks before reloading over unsaved changes", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<OfficialContactsSettings csrfToken="csrf" />);
    fireEvent.change(await screen.findByDisplayValue("113"), { target: { value: "110" } });
    fireEvent.click(screen.getByRole("button", { name: "重新載入" }));
    expect(confirm).toHaveBeenCalledOnce();
    expect(getOfficialContacts).toHaveBeenCalledTimes(1);
    expect(screen.getByDisplayValue("110")).toBeVisible();
    confirm.mockRestore();
  });
});
