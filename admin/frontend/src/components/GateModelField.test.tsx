import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { expect, it } from "vitest";
import GateModelField from "./GateModelField";

function Harness({ initial }: { initial: string }) {
  const [value, setValue] = useState(initial);
  return (
    <>
      <GateModelField value={value} onChange={setValue} />
      <output aria-label="目前值">{value}</output>
    </>
  );
}

it("shows a preset by name and switches between presets", () => {
  render(<Harness initial="typesafe/jev-1.14-20261014" />);
  const select = screen.getByRole("combobox", { name: "Gate 模型" });
  expect(select).toHaveDisplayValue("Jev 1.14（專用審查）");
  expect(screen.queryByLabelText("自訂 Gate 模型 ID")).not.toBeInTheDocument();
  fireEvent.change(select, { target: { value: "openai/gpt-4.1-mini" } });
  expect(screen.getByLabelText("目前值")).toHaveTextContent("openai/gpt-4.1-mini");
});

it("keeps an unlisted model as a custom entry that can be edited", () => {
  render(<Harness initial="synthetic/gate" />);
  expect(screen.getByRole("combobox", { name: "Gate 模型" })).toHaveDisplayValue("自訂模型…");
  fireEvent.change(screen.getByLabelText("自訂 Gate 模型 ID"), { target: { value: "synthetic/other" } });
  expect(screen.getByLabelText("目前值")).toHaveTextContent("synthetic/other");
});
