import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as Y from "yjs";

import {
  CollaborationError,
  CollaborationProvider,
  getLiveProvider,
  getOrCreateProvider,
} from "./CollaborationProvider";

const MSG_SYNC_STEP1 = 0;
const MSG_SYNC_STEP2 = 1;
const MSG_UPDATE = 2;
const MSG_AUTH = 5;

class FakeWebSocket {
  static last: FakeWebSocket | null = null;
  // The provider compares readyState against these, so the stand-in has to
  // carry them too.
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;

  readyState = 1; // OPEN
  binaryType = "";
  url: string;
  sent: Uint8Array[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: ArrayBuffer }) => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  onerror: (() => void) | null = null;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.last = this;
  }

  send(data: Uint8Array) {
    this.sent.push(data);
  }

  close() {
    this.readyState = 3;
  }

  /** The socket goes away the way a network does — no close frame from us. */
  drop(code = 1006) {
    this.readyState = FakeWebSocket.CLOSED;
    this.onclose?.({ code });
  }

  /** Frames the socket was sent, by leading message-type byte. */
  framesOfType(type: number): Uint8Array[] {
    return this.sent.filter((frame) => frame[0] === type).map((frame) => frame.slice(1));
  }

  /** Deliver a server frame to the provider. */
  deliver(type: number, payload: Uint8Array) {
    const frame = new Uint8Array(1 + payload.length);
    frame[0] = type;
    frame.set(payload, 1);
    this.onmessage?.({ data: frame.buffer as ArrayBuffer });
  }
}

let counter = 0;
const opened: CollaborationProvider[] = [];

/** A connected provider over a fake socket, with ``doc`` as its state. */
const connect = (doc: Y.Doc) => {
  counter += 1;
  const provider = new CollaborationProvider("ws://test/ws", doc, {}, `/connection-${counter}`);
  opened.push(provider);
  const socket = FakeWebSocket.last as FakeWebSocket;
  socket.onopen?.();
  return { provider, socket };
};

/** The state vector of a peer holding ``doc``'s content. */
const stateVectorOf = (doc: Y.Doc) => Y.encodeStateVector(doc);

beforeEach(() => {
  vi.stubGlobal("WebSocket", FakeWebSocket as unknown as typeof WebSocket);
  FakeWebSocket.last = null;
});

afterEach(() => {
  // Destroy providers so no pending reconnect timer outlives its test.
  while (opened.length) opened.pop()?.destroy();
});

describe("CollaborationProvider sync handshake", () => {
  it("answers the server's SYNC_STEP1 with the state the server is missing", () => {
    // A client holding work the room has never seen — what a tab looks like
    // after the server rebuilt its room from an older row.
    const doc = new Y.Doc();
    doc.getMap("cells").set("A1", "kept");
    const { socket } = connect(doc);

    socket.deliver(MSG_SYNC_STEP1, stateVectorOf(new Y.Doc()));

    const answers = socket.framesOfType(MSG_SYNC_STEP2);
    expect(answers).toHaveLength(1);

    // What came back reconstructs the work on a doc that never had it.
    const server = new Y.Doc();
    Y.applyUpdate(server, answers[0]);
    expect(server.getMap("cells").get("A1")).toBe("kept");
  });

  it("stays quiet when the server already has everything it holds", () => {
    const doc = new Y.Doc();
    doc.getMap("cells").set("A1", "shared");
    const { socket } = connect(doc);

    // The server's state vector already covers this client's doc.
    socket.deliver(MSG_SYNC_STEP1, stateVectorOf(doc));

    expect(socket.framesOfType(MSG_SYNC_STEP2)).toHaveLength(0);
  });

  it("sends its own SYNC_STEP1 on connect, so both directions settle", () => {
    const { socket } = connect(new Y.Doc());

    expect(socket.framesOfType(MSG_SYNC_STEP1)).toHaveLength(1);
  });

  it("relays local edits as updates without echoing what the server sent", () => {
    const doc = new Y.Doc();
    const { socket } = connect(doc);
    const peer = new Y.Doc();
    peer.getMap("cells").set("B2", "from a peer");

    socket.deliver(MSG_UPDATE, Y.encodeStateAsUpdate(peer));
    const afterRemote = socket.framesOfType(MSG_UPDATE).length;

    doc.getMap("cells").set("C3", "mine");

    expect(doc.getMap("cells").get("B2")).toBe("from a peer");
    // The peer's update was applied but not sent back; the local edit was sent.
    expect(socket.framesOfType(MSG_UPDATE)).toHaveLength(afterRemote + 1);
  });
});

describe("CollaborationProvider across an outage", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("hands over work done while the connection was gone", () => {
    const doc = new Y.Doc();
    const { provider, socket } = connect(doc);
    socket.deliver(MSG_SYNC_STEP2, Y.encodeStateAsUpdate(new Y.Doc()));

    socket.drop();
    // ...and the writing carries on into the local doc.
    doc.getMap("cells").set("A1", "written with no connection");

    provider.resume();
    const reconnected = FakeWebSocket.last as FakeWebSocket;
    expect(reconnected).not.toBe(socket);
    reconnected.onopen?.();

    // The room asks what this client is holding that it has never seen.
    reconnected.deliver(MSG_SYNC_STEP1, stateVectorOf(new Y.Doc()));

    const answers = reconnected.framesOfType(MSG_SYNC_STEP2);
    expect(answers).toHaveLength(1);
    const room = new Y.Doc();
    Y.applyUpdate(room, answers[0]);
    expect(room.getMap("cells").get("A1")).toBe("written with no connection");
  });

  it("comes back when the network does", () => {
    const { socket } = connect(new Y.Doc());
    socket.drop();

    window.dispatchEvent(new Event("online"));

    expect(FakeWebSocket.last).not.toBe(socket);
  });

  it("reports a lost connection as recoverable, once, and keeps trying", async () => {
    vi.useFakeTimers();
    const { provider } = connect(new Y.Doc());
    const errors: Error[] = [];
    provider.on("error", (error) => errors.push(error));

    for (let i = 0; i < 8; i += 1) {
      const current = FakeWebSocket.last as FakeWebSocket;
      current.drop();
      await vi.advanceTimersByTimeAsync(30_000);
      expect(FakeWebSocket.last).not.toBe(current);
    }

    expect(errors).toHaveLength(1);
    expect(errors[0]).toBeInstanceOf(CollaborationError);
    expect((errors[0] as CollaborationError).recoverable).toBe(true);
  });

  it("reports being refused, again and again, as final", async () => {
    vi.useFakeTimers();
    const { provider } = connect(new Y.Doc());
    const errors: Error[] = [];
    provider.on("error", (error) => errors.push(error));

    for (let i = 0; i < 3; i += 1) {
      (FakeWebSocket.last as FakeWebSocket).drop(1008);
      await vi.advanceTimersByTimeAsync(30_000);
    }

    expect(errors).toHaveLength(1);
    expect((errors[0] as CollaborationError).recoverable).toBe(false);
    expect(provider.status).toBe("error");
  });

  it("comes back as a reader when the room closes it for losing write", async () => {
    // The room closes a writer who has lost write; the next socket is admitted
    // at the level they now hold, so one refusal is not the end.
    vi.useFakeTimers();
    const { provider, socket } = connect(new Y.Doc());
    const errors: Error[] = [];
    provider.on("error", (error) => errors.push(error));

    socket.drop(1008);
    await vi.advanceTimersByTimeAsync(30_000);
    const again = FakeWebSocket.last as FakeWebSocket;
    again.onopen?.();

    expect(again).not.toBe(socket);
    expect(errors).toHaveLength(0);
    expect(provider.status).toBe("connected");
  });
});

describe("connecting and disconnecting", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("keeps the socket when a disconnect is followed at once by a connect", () => {
    // React Strict Mode unmounts and remounts the plugin straight away.
    vi.useFakeTimers();
    const { provider, socket } = connect(new Y.Doc());

    provider.disconnect();
    provider.connect();
    vi.advanceTimersByTime(1000);

    expect(socket.readyState).toBe(FakeWebSocket.OPEN);
    expect(FakeWebSocket.last).toBe(socket);
  });

  it("closes the socket when nothing reconnects", () => {
    vi.useFakeTimers();
    const { provider, socket } = connect(new Y.Doc());

    provider.disconnect();
    vi.advanceTimersByTime(1000);

    expect(socket.readyState).toBe(FakeWebSocket.CLOSED);
    expect(provider.status).toBe("disconnected");
  });

  it("sends its credential in the first frame, never the address", () => {
    const { socket } = connect(new Y.Doc());

    expect(socket.sent[0][0]).toBe(MSG_AUTH);
    expect(socket.url).not.toContain("token");
  });
});

describe("joining a connection that already exists", () => {
  const url = "ws://test/api/v1/c/1/collaboration/files/9/collaborate";

  it("hands back the provider already serving that address", () => {
    const provider = getOrCreateProvider(url, new Y.Doc(), { connect: true });
    opened.push(provider);

    expect(getLiveProvider(url)).toBe(provider);
  });

  it("hands back nothing once it has been destroyed", () => {
    const provider = getOrCreateProvider(url, new Y.Doc(), { connect: true });
    provider.destroy();

    expect(getLiveProvider(url)).toBeNull();
  });

  it("reuses the provider for the same doc and replaces it for another", () => {
    const doc = new Y.Doc();
    const first = getOrCreateProvider(url, doc, { connect: true });
    opened.push(first);

    expect(getOrCreateProvider(url, doc)).toBe(first);

    const second = getOrCreateProvider(url, new Y.Doc(), { connect: true });
    opened.push(second);
    expect(second).not.toBe(first);
    expect(first.destroyed).toBe(true);
  });
});

describe("edits made without a socket", () => {
  it("has nothing to hand over while the socket is open", () => {
    const doc = new Y.Doc();
    const { provider, socket } = connect(doc);
    socket.deliver(MSG_SYNC_STEP2, Y.encodeStateAsUpdate(new Y.Doc()));
    doc.getMap("cells").set("A1", "sent live");

    expect(provider.unsentEdits()).toBeNull();
  });

  it("hands over what was written after the socket dropped", () => {
    const doc = new Y.Doc();
    const { provider, socket } = connect(doc);
    socket.deliver(MSG_SYNC_STEP1, stateVectorOf(new Y.Doc()));
    socket.deliver(MSG_SYNC_STEP2, Y.encodeStateAsUpdate(new Y.Doc()));
    socket.drop();
    expect(provider.unsentEdits()).toBeNull();

    doc.getMap("cells").set("A1", "written offline");
    const unsent = provider.unsentEdits();

    expect(unsent).not.toBeNull();
    const room = new Y.Doc();
    Y.applyUpdate(room, (unsent as { update: Uint8Array }).update);
    expect(room.getMap("cells").get("A1")).toBe("written offline");
  });

  it("has nothing further once they are handed over", () => {
    const doc = new Y.Doc();
    const { provider, socket } = connect(doc);
    socket.deliver(MSG_SYNC_STEP2, Y.encodeStateAsUpdate(new Y.Doc()));
    socket.drop();
    doc.getMap("cells").set("A1", "written offline");

    provider.handedOver((provider.unsentEdits() as { stateVector: Uint8Array }).stateVector);

    expect(provider.unsentEdits()).toBeNull();
  });

  it("holds what it already sent too, for a save that can't wait", () => {
    const doc = new Y.Doc();
    const { provider, socket } = connect(doc);
    socket.deliver(MSG_SYNC_STEP1, stateVectorOf(new Y.Doc()));
    socket.deliver(MSG_SYNC_STEP2, Y.encodeStateAsUpdate(new Y.Doc()));
    doc.getMap("cells").set("A1", "sent live");

    const room = new Y.Doc();
    Y.applyUpdate(room, provider.editsSinceJoin().update);
    expect(room.getMap("cells").get("A1")).toBe("sent live");
  });
});
