import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { X } from "lucide-react";
import { api } from "../lib/api";
import { useAction } from "../lib/queries";
import type { Company } from "../lib/types";
import { Button, ErrorNote, Field, inputClass } from "./ui";

export default function CreateCompanyDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [objective, setObjective] = useState("");
  const [budget, setBudget] = useState("5");
  const create = useAction((body: object) => api<Company>("/companies", { method: "POST", body }));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const company = await create.mutateAsync({ name, description, objective, ai_budget_limit: budget });
    onClose();
    void navigate(`/companies/${company.id}`);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/60 px-4 py-16" role="dialog" aria-modal="true">
      <form onSubmit={submit} className="w-full max-w-lg rounded-xl border border-slate-800 bg-slate-900 shadow-2xl">
        <header className="flex items-center justify-between border-b border-slate-800 px-5 py-3">
          <h2 className="font-semibold text-slate-50">New autonomous company</h2>
          <button type="button" onClick={onClose} className="rounded p-1 text-slate-400 hover:bg-slate-800" aria-label="Close">
            <X className="size-4" />
          </button>
        </header>
        <div className="space-y-4 p-5">
          <p className="text-sm text-slate-400">
            The company starts with a founding team: a CEO plus research, product, technology and finance directors. Nothing
            runs until you press Start.
          </p>
          <Field label="Name">
            <input className={inputClass} required minLength={2} maxLength={120} value={name} onChange={(e) => setName(e.target.value)}
              placeholder="Northwind Labs" />
          </Field>
          <Field label="Description (optional)">
            <input className={inputClass} maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)} />
          </Field>
          <Field label="Objective (optional)" hint="Leave empty for the default: find and validate a profitable IT product to build.">
            <textarea className={inputClass} rows={3} maxLength={4000} value={objective} onChange={(e) => setObjective(e.target.value)} />
          </Field>
          <Field label="AI budget (GBP)" hint="A hard limit. Agents pause and ask you before any call that could exceed it.">
            <input className={inputClass} type="number" min="0" max="10000" step="0.01" required value={budget}
              onChange={(e) => setBudget(e.target.value)} />
          </Field>
          <ErrorNote error={create.error} />
        </div>
        <footer className="flex justify-end gap-2 border-t border-slate-800 px-5 py-3">
          <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
          <Button type="submit" busy={create.isPending}>Create company</Button>
        </footer>
      </form>
    </div>
  );
}
