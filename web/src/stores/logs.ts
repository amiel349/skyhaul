// The Logs page's two read-only lists (GET /commands and GET /mission-events, ADR 0024), newest first, paged
// by cursor. Each list is a "feed" with the filter it was read for. No live updates: the page's Refresh
// button reads the first page again. An answer that arrives after the filter changed is dropped.
import { defineStore } from "pinia";
import { shallowReactive } from "vue";
import { api } from "../api/client";
import type {
  CommandLogEntry,
  CommandStatus,
  CommandType,
  MissionEventKind,
  MissionEventLogEntry,
} from "../api/types";

/** What the Commands tab asks the server for. An unset field is no filter. */
export interface CommandQuery {
  droneId?: string;
  type?: CommandType;
  status?: CommandStatus;
  /** ISO UTC, inclusive. */
  since?: string;
  /** ISO UTC, exclusive. */
  until?: string;
}

/** What the Mission events tab asks the server for. */
export interface EventQuery {
  missionId?: string;
  droneId?: string;
  kind?: MissionEventKind;
  since?: string;
  until?: string;
}

export type LogTab = "commands" | "events";

export interface Feed<T> {
  items: T[];
  /** The next page of `key`'s filter, or null on the last page. */
  cursor: string | null;
  /** The filter the items and the cursor belong to. */
  key: string;
  /** The first page of `key` has been read. */
  loaded: boolean;
  /** The first page could not be read (the items we hold stay). */
  failed: boolean;
  loadingMore: boolean;
  moreFailed: boolean;
  /** The server answered 403: this account may not read the log. */
  forbidden: boolean;
}

interface Answer<T> {
  data: { items: T[]; next_cursor?: string | null } | undefined;
  status: number;
}
type Reader<T, Q> = (query: Q, cursor?: string) => Promise<Answer<T>>;

const emptyFeed = <T>(): Feed<T> => ({
  items: [],
  cursor: null,
  key: "",
  loaded: false,
  failed: false,
  loadingMore: false,
  moreFailed: false,
  forbidden: false,
});

const PAGE_SIZE = 200;

/** One list with its paging rules. `seq` numbers every first-page read: only the newest one may write. */
function makeFeed<T extends { id: string | number }, Q>(read: Reader<T, Q>) {
  const feed = shallowReactive<Feed<T>>(emptyFeed<T>());
  let seq = 0;

  async function safeRead(query: Q, cursor?: string): Promise<Answer<T>> {
    try {
      return await read(query, cursor);
    } catch {
      return { data: undefined, status: 0 };
    }
  }

  /** The first page for this filter. Items of another filter go at once; a refresh keeps its items until the answer. */
  async function load(query: Q): Promise<void> {
    const mine = ++seq;
    const key = JSON.stringify(query);
    // A refresh that fails keeps the rows, so it keeps the way to the deeper pages too.
    const heldCursor = feed.key === key ? feed.cursor : null;
    if (feed.key !== key) {
      feed.items = [];
      feed.loaded = false;
    }
    feed.key = key;
    feed.cursor = null;
    feed.failed = false;
    feed.forbidden = false;
    feed.moreFailed = false;
    // A load more of the previous filter may still be on its way: it must not block this one's.
    feed.loadingMore = false;
    const { data, status } = await safeRead(query);
    if (mine !== seq) return;
    if (!data) {
      feed.forbidden = status === 403;
      feed.failed = status !== 403;
      if (feed.failed) feed.cursor = heldCursor;
      return;
    }
    feed.items = data.items;
    feed.cursor = data.next_cursor ?? null;
    feed.loaded = true;
  }

  /** The next page of the filter of the last load. A call for another filter does nothing. */
  async function loadMore(query: Q): Promise<void> {
    const mine = seq;
    const cursor = feed.cursor;
    if (!cursor || feed.loadingMore || feed.key !== JSON.stringify(query)) return;
    feed.loadingMore = true;
    feed.moreFailed = false;
    const { data } = await safeRead(query, cursor);
    // A newer load took over: its state is not ours to touch.
    if (mine !== seq) return;
    feed.loadingMore = false;
    if (!data) {
      feed.moreFailed = true;
      return;
    }
    const held = new Set(feed.items.map((item) => item.id));
    feed.items = [...feed.items, ...data.items.filter((item) => !held.has(item.id))];
    feed.cursor = data.next_cursor ?? null;
  }

  function reset(): void {
    seq += 1;
    Object.assign(feed, emptyFeed<T>());
  }

  return { feed, load, loadMore, reset };
}

export const useLogsStore = defineStore("logs", () => {
  const commands = makeFeed<CommandLogEntry, CommandQuery>(async (query, cursor) => {
    const { data, response } = await api.GET("/commands", {
      params: {
        query: {
          drone_id: query.droneId,
          type: query.type,
          status: query.status,
          since: query.since,
          until: query.until,
          limit: PAGE_SIZE,
          cursor,
        },
      },
    });
    return { data, status: response.status };
  });

  const events = makeFeed<MissionEventLogEntry, EventQuery>(async (query, cursor) => {
    const { data, response } = await api.GET("/mission-events", {
      params: {
        query: {
          mission_id: query.missionId,
          drone_id: query.droneId,
          kind: query.kind,
          since: query.since,
          until: query.until,
          limit: PAGE_SIZE,
          cursor,
        },
      },
    });
    return { data, status: response.status };
  });

  /** Forget everything (sign-out): the next account must not see this one's log. */
  function reset(): void {
    commands.reset();
    events.reset();
  }

  return {
    commands: commands.feed,
    events: events.feed,
    loadCommands: commands.load,
    moreCommands: commands.loadMore,
    loadEvents: events.load,
    moreEvents: events.loadMore,
    reset,
  };
});
