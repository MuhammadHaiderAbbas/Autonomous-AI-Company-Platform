import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, streamEvents } from "./api";
import { SERVERLESS } from "./supabase";
import { keys } from "./queries";
import type { AuditEvent } from "./types";

/** Live activity for one company. New events also refresh that company's data (debounced). */
export function useCompanyEvents(companyId: string, limit = 60) {
  return SERVERLESS ? useCachedEvents(companyId, limit) : useStreamedEvents(companyId, limit);
}

/** Serverless mode has no event stream: read the audit log the runner cached, every few seconds. */
function useCachedEvents(companyId: string, limit: number) {
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const qc = useQueryClient();

  useEffect(() => {
    setEvents([]);
    let stopped = false;
    let newest = -1;
    const load = async () => {
      try {
        const rows = await api<AuditEvent[]>(`/companies/${companyId}/audit`);
        if (stopped) return;
        const top = rows.reduce((m, e) => Math.max(m, e.id), 0);
        if (newest >= 0 && top > newest) {
          void qc.invalidateQueries({ queryKey: keys.company(companyId) });
          void qc.invalidateQueries({ queryKey: keys.companies });
          void qc.invalidateQueries({ queryKey: keys.approvals });
        }
        newest = Math.max(newest, top);
        setEvents([...rows].sort((a, b) => b.id - a.id).slice(0, limit));
        setConnected(true);
      } catch {
        if (!stopped) setConnected(false);
      }
    };
    void load();
    const timer = window.setInterval(load, 8000);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [companyId, limit, qc]);

  return { events, connected };
}

function useStreamedEvents(companyId: string, limit: number) {
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const qc = useQueryClient();
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => {
    setEvents([]);
    const controller = new AbortController();
    let stopped = false;
    let lastId = 0;
    const startedAt = Date.now();
    const refresh = () => {
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => {
        void qc.invalidateQueries({ queryKey: keys.company(companyId) });
        void qc.invalidateQueries({ queryKey: keys.companies });
        void qc.invalidateQueries({ queryKey: keys.approvals });
      }, 400);
    };
    const onEvent = (data: unknown) => {
      if (stopped) return;
      const event = data as AuditEvent;
      lastId = Math.max(lastId, event.id);
      setEvents((prev) =>
        prev.some((e) => e.id === event.id) ? prev : [event, ...prev].sort((a, b) => b.id - a.id).slice(0, limit),
      );
      // The first burst is history; only later events mean something changed.
      if (Date.now() - startedAt > 1500) refresh();
    };
    const run = async () => {
      while (!stopped) {
        try {
          await streamEvents(`/companies/${companyId}/events?after_id=${lastId}`, onEvent, controller.signal, () => {
            if (!stopped) setConnected(true);
          });
        } catch {
          /* dropped: reconnect below */
        }
        if (stopped) return;
        setConnected(false);
        await new Promise((r) => setTimeout(r, 3000));
      }
    };
    void run();
    return () => {
      stopped = true;
      controller.abort();
      window.clearTimeout(timer.current);
    };
  }, [companyId, limit, qc]);

  return { events, connected };
}
