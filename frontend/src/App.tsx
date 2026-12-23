import { useEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  Check,
  ChevronRight,
  CircleHelp,
  Copy,
  Crown,
  Gamepad2,
  Heart,
  LoaderCircle,
  Link2,
  LockKeyhole,
  RotateCcw,
  Sparkles,
  UsersRound,
  UserMinus,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { api, type Card, type Category, type Credential, type Player, type RoomState, socketUrl } from "./api";

type DialogMode = "create" | "join" | "local" | null;
type Screen = "home" | "lobby" | "game" | "results";
type SavedSession = { code: string; credentials: Credential[] };

const categories: Category[] = ["Hero", "Fruit", "Colour", "Animal", "Food", "Sports", "Custom"];
const categoryEmojis: Record<Category, string> = {
  Hero: "🦸",
  Fruit: "🍓",
  Colour: "🎨",
  Animal: "🐯",
  Food: "🍕",
  Sports: "⚽",
  Custom: "✨",
};
const avatars = ["🧑🏽", "👩🏻", "👨🏾", "👩🏽", "🦊", "🐼"];

function App() {
  const [screen, setScreen] = useState<Screen>("home");
  const [dialog, setDialog] = useState<DialogMode>(null);
  const [roomCode, setRoomCode] = useState("");
  const [room, setRoom] = useState<RoomState | null>(null);
  const [credentials, setCredentials] = useState<Credential[]>([]);
  const [playerName, setPlayerName] = useState("");
  const [avatar, setAvatar] = useState(avatars[0]);
  const [localNames, setLocalNames] = useState("");
  const [joinCode, setJoinCode] = useState("");
  const [favoriteValue, setFavoriteValue] = useState("");
  const [favoriteCategory, setFavoriteCategory] = useState<Category>("Animal");
  const [editingFavorite, setEditingFavorite] = useState(false);
  const [selectedCard, setSelectedCard] = useState<string | null>(null);
  const [privateViewOpen, setPrivateViewOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [connection, setConnection] = useState<"connected" | "reconnecting">("connected");
  const [soundOn, setSoundOn] = useState(false);
  const [copied, setCopied] = useState(false);
  const [inviteCopied, setInviteCopied] = useState(false);
  const priorTurn = useRef<string | null>(null);
  const audioContext = useRef<AudioContext | null>(null);

  const currentCredential = useMemo(() => {
    if (!room || credentials.length === 0) return null;
    const targetPlayer =
      room.mode === "local" && room.status === "game"
        ? room.current_turn
        : room.mode === "local" && room.status === "lobby"
          ? room.players.find((player) => !player.has_favorites)?.id
          : null;
    return credentials.find((entry) => entry.player_id === targetPlayer) ?? credentials[0];
  }, [room, credentials]);

  function saveSession(code: string, logins: Credential[]) {
    sessionStorage.setItem("sed-session", JSON.stringify({ code, credentials: logins } satisfies SavedSession));
  }

  function showRoom(nextRoom: RoomState) {
    setRoom(nextRoom);
    setScreen(nextRoom.status === "lobby" ? "lobby" : nextRoom.status === "game" ? "game" : "results");
  }

  function handleRemovedSession(message = "The host removed you from this room.") {
    sessionStorage.removeItem("sed-session");
    setRoom(null);
    setRoomCode("");
    setCredentials([]);
    setScreen("home");
    setError(message);
  }

  function playSound(kind: "pass" | "win") {
    if (!soundOn || typeof window.AudioContext === "undefined") return;
    const context = audioContext.current ?? new window.AudioContext();
    audioContext.current = context;
    const oscillator = context.createOscillator();
    const gain = context.createGain();
    oscillator.type = "sine";
    oscillator.frequency.value = kind === "win" ? 740 : 420;
    gain.gain.setValueAtTime(0.08, context.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, context.currentTime + 0.2);
    oscillator.connect(gain);
    gain.connect(context.destination);
    oscillator.start();
    oscillator.stop(context.currentTime + 0.2);
  }

  useEffect(() => {
    const stored = sessionStorage.getItem("sed-session");
    if (!stored) return;
    let session: SavedSession;
    try {
      session = JSON.parse(stored) as SavedSession;
    } catch {
      sessionStorage.removeItem("sed-session");
      return;
    }
    if (!session.code || !session.credentials?.length) {
      sessionStorage.removeItem("sed-session");
      return;
    }
    setRoomCode(session.code);
    setCredentials(session.credentials);
    api
      .state(session.code, session.credentials[0].token)
      .then((result) => showRoom(result.room))
      .catch(() => {
        sessionStorage.removeItem("sed-session");
        setError("Your saved game session has expired. Create or join a new room to play.");
      });
  }, []);

  useEffect(() => {
    const inviteUrl = new URL(window.location.href);
    const inviteCode = inviteUrl.searchParams.get("room")?.trim();
    if (!inviteCode) return;

    setJoinCode(inviteCode.toUpperCase());
    setDialog("join");
    inviteUrl.searchParams.delete("room");
    window.history.replaceState(
      window.history.state,
      "",
      `${inviteUrl.pathname}${inviteUrl.search}${inviteUrl.hash}`,
    );
  }, []);

  useEffect(() => {
    if (!room || !roomCode || !currentCredential || screen === "home") return;
    let stopped = false;
    let reconnectTimer: number | undefined;
    let socket: WebSocket | undefined;
    let retry = 600;

    const connect = () => {
      if (stopped) return;
      socket = new WebSocket(socketUrl(roomCode, currentCredential.token));
      socket.onopen = () => {
        retry = 600;
        setConnection("connected");
      };
      socket.onmessage = (event) => {
        const message = JSON.parse(event.data) as { type: string; state?: RoomState };
        if (message.type === "state" && message.state) {
          setRoom(message.state);
          setScreen(
            message.state.status === "lobby"
              ? "lobby"
              : message.state.status === "game"
                ? "game"
                : "results",
          );
        }
      };
      socket.onerror = () => socket?.close();
      socket.onclose = (event) => {
        if (stopped) return;
        if (event.code === 4403 || event.code === 4401) {
          handleRemovedSession();
          return;
        }
        if (event.code === 4402) {
          handleRemovedSession("This player session has left the room.");
          return;
        }
        setConnection("reconnecting");
        reconnectTimer = window.setTimeout(connect, retry);
        retry = Math.min(retry * 1.7, 8000);
      };
    };
    connect();
    const poll = window.setInterval(() => {
      api
        .state(roomCode, currentCredential.token)
        .then((result) => {
          if (!stopped) {
            setRoom(result.room);
            setScreen(
              result.room.status === "lobby"
                ? "lobby"
                : result.room.status === "game"
                  ? "game"
                  : "results",
            );
          }
        })
        .catch((reason: unknown) => {
          if (!stopped) {
            setConnection("reconnecting");
            if (reason instanceof Error && reason.message === "A valid player session is required.") {
              handleRemovedSession();
            }
          }
        });
    }, 5000);
    return () => {
      stopped = true;
      window.clearInterval(poll);
      if (reconnectTimer) window.clearTimeout(reconnectTimer);
      socket?.close();
    };
  }, [roomCode, currentCredential?.token, screen === "home"]);

  useEffect(() => {
    if (room?.mode === "local" && room.status === "game" && room.current_turn !== priorTurn.current) {
      setPrivateViewOpen(false);
      setSelectedCard(null);
      priorTurn.current = room.current_turn;
    }
  }, [room?.mode, room?.status, room?.current_turn]);

  useEffect(() => {
    const player = room?.players.find((member) => member.id === currentCredential?.player_id);
    if (!room || !player) return;
    setFavoriteCategory(player.category ?? room.category ?? "Animal");
    setFavoriteValue(player.favorite ?? "");
    setEditingFavorite(false);
  }, [roomCode, currentCredential?.player_id]);

  function applyResult(result: { room: RoomState }) {
    setError("");
    showRoom(result.room);
  }

  async function enterRoom() {
    setError("");
    setLoading(true);
    try {
      const name = playerName.trim();
      if (!name) throw new Error("Please enter your name.");
      if (dialog === "join") {
        const result = await api.join(joinCode.trim(), name, avatar);
        const logins = [{ player_id: result.player_id, token: result.token }];
        setCredentials(logins);
        setRoomCode(result.room.code);
        saveSession(result.room.code, logins);
        showRoom(result.room);
      } else if (dialog === "create") {
        const result = await api.create(name, "multiplayer", avatar);
        const logins = [{ player_id: result.player_id, token: result.token }];
        setCredentials(logins);
        setRoomCode(result.room.code);
        saveSession(result.room.code, logins);
        showRoom(result.room);
      } else if (dialog === "local") {
        const participants = localNames
          .split(",")
          .map((entry) => entry.trim())
          .filter(Boolean);
        if (participants.length < 2) throw new Error("Add at least two other players (three players total).");
        if (participants.length > 7) throw new Error("Same-device games support up to eight players.");
        const created = await api.create(name, "local", avatar);
        const logins: Credential[] = [{ player_id: created.player_id, token: created.token }];
        let latest = created.room;
        for (const participant of participants) {
          const joined = await api.join(latest.code, participant, avatars[(logins.length) % avatars.length]);
          logins.push({ player_id: joined.player_id, token: joined.token });
          latest = joined.room;
        }
        setCredentials(logins);
        setRoomCode(latest.code);
        saveSession(latest.code, logins);
        showRoom(latest);
      }
      setDialog(null);
      setPlayerName("");
      setAvatar(avatars[0]);
      setJoinCode("");
      setLocalNames("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not enter the room.");
    } finally {
      setLoading(false);
    }
  }

  async function submitFavorites() {
    if (!room || !currentCredential) return;
    setError("");
    setLoading(true);
    try {
      const saved = await api.favorite(roomCode, currentCredential.token, favoriteCategory, favoriteValue);
      const ready = room.mode === "local"
        ? await api.ready(roomCode, currentCredential.token, true)
        : saved;
      applyResult(ready);
      setFavoriteValue("");
      setEditingFavorite(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not save your favourites.");
    } finally {
      setLoading(false);
    }
  }

  async function toggleReady() {
    if (!room || !currentCredential) return;
    try {
      applyResult(await api.ready(roomCode, currentCredential.token, true));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not update your ready status.");
    }
  }

  async function startGame() {
    if (!hostCredential) return;
    setLoading(true);
    try {
      applyResult(await api.start(roomCode, hostCredential.token));
      playSound("pass");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not start the game.");
    } finally {
      setLoading(false);
    }
  }

  async function passCard() {
    if (!currentCredential || !selectedCard) return;
    try {
      applyResult(await api.pass(roomCode, currentCredential.token, selectedCard));
      setSelectedCard(null);
      if (room?.mode === "local") setPrivateViewOpen(false);
      playSound("pass");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not pass that card.");
    }
  }

  async function callSed() {
    if (!currentCredential) return;
    try {
      applyResult(await api.sed(roomCode, currentCredential.token));
      setPrivateViewOpen(false);
      playSound("win");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not call SED.");
    }
  }

  async function restartGame() {
    if (!hostCredential) return;
    setLoading(true);
    try {
      applyResult(await api.reset(roomCode, hostCredential.token));
      setFavoriteValue("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not restart the game.");
    } finally {
      setLoading(false);
    }
  }

  async function changeDirection(direction: "clockwise" | "anticlockwise") {
    if (!currentCredential) return;
    try {
      applyResult(await api.direction(roomCode, currentCredential.token, direction));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not change the passing direction.");
    }
  }

  async function removePlayer(playerId: string, name: string) {
    if (!room || !hostCredential || !window.confirm(`Remove ${name} from this room?`)) return;
    try {
      const result = await api.removePlayer(roomCode, hostCredential.token, playerId);
      const remainingCredentials = credentials.filter((entry) => entry.player_id !== playerId);
      setCredentials(remainingCredentials);
      saveSession(roomCode, remainingCredentials);
      setFavoriteValue("");
      applyResult(result);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not remove that player.");
    }
  }

  async function copyRoomCode() {
    try {
      await navigator.clipboard.writeText(roomCode);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setError("Clipboard access is unavailable. Share the room code shown here.");
    }
  }

  async function copyInviteLink() {
    const inviteUrl = new URL(window.location.href);
    inviteUrl.searchParams.set("room", roomCode);
    inviteUrl.hash = "";
    const inviteLink = inviteUrl.toString();
    try {
      await navigator.clipboard.writeText(inviteLink);
      setInviteCopied(true);
      window.setTimeout(() => setInviteCopied(false), 2200);
    } catch {
      setError(`Clipboard access is unavailable. Share this invite link: ${inviteLink}`);
    }
  }

  async function returnHome() {
    if (room && credentials.length > 0) {
      const successor = room.players.find((player) => player.id !== room.host_id);
      const confirmation = room.mode === "local"
        ? "End this same-device game for everyone and return home?"
        : currentCredential?.player_id === room.host_id && successor
          ? `Leave this room? ${successor.name} will become the host and your seat will be released.`
          : "Leave this room? Your seat and favourite will be released.";
      if (!window.confirm(confirmation)) return;

      const exitCredential = room.mode === "local"
        ? credentials.find((entry) => entry.player_id === room.host_id)
        : currentCredential;
      if (!exitCredential) {
        setError("Could not find the session needed to leave this room.");
        return;
      }

      setLoading(true);
      try {
        await api.leave(roomCode, exitCredential.token);
      } catch (reason) {
        setError(reason instanceof Error ? reason.message : "Could not leave this room.");
        setLoading(false);
        return;
      }
      setLoading(false);
    }
    sessionStorage.removeItem("sed-session");
    setRoom(null);
    setRoomCode("");
    setCredentials([]);
    setScreen("home");
    setError("");
  }

  const chosenPlayers = room?.players.filter((player) => player.has_favorites && player.ready).length ?? 0;
  const hostCredential = room ? credentials.find((entry) => entry.player_id === room.host_id) : null;
  const isHost = Boolean(room && hostCredential);
  const currentPlayer = room?.players.find((player) => player.id === room.current_turn);
  const isMyTurn = Boolean(room && currentCredential && room.current_turn === currentCredential.player_id);
  const opponents = room?.players.filter((player) => player.id !== currentCredential?.player_id) ?? [];
  const selfPlayer = room?.players.find((player) => player.id === currentCredential?.player_id);
  const needsFavorites = Boolean(
    room && currentCredential && (!selfPlayer?.has_favorites || editingFavorite),
  );
  const sedHand = useMemo(() => {
    if (!room || !currentCredential) {
      return {
        matchingIds: new Set<string>(),
        extraIds: new Set<string>(),
        eligible: false,
        message: "You need exactly three matching cards to call SED.",
      };
    }

    const groups = new Map<string, Card[]>();
    for (const card of room.hand) {
      const key = JSON.stringify([card.category, card.value.trim().toLowerCase()]);
      const group = groups.get(key) ?? [];
      group.push(card);
      groups.set(key, group);
    }
    const matchingCards = [...groups.values()].find((group) => group.length >= 3)?.slice(0, 3) ?? [];
    const matchingIds = new Set(matchingCards.map((card) => card.id));
    const extraIds = new Set(
      matchingCards.length === 3
        ? room.hand.filter((card) => !matchingIds.has(card.id)).map((card) => card.id)
        : [],
    );
    const player = room.players.find((member) => member.id === currentCredential.player_id);
    const eligible =
      room.status === "game" &&
      player?.active === true &&
      room.hand.length === 3 &&
      matchingCards.length === 3;

    return {
      matchingIds,
      extraIds,
      eligible,
      message: eligible
        ? "You have three matching cards! You can call SED."
        : room.hand.length > 3
          ? "Pass your extra card before calling SED."
          : "You need exactly three matching cards to call SED.",
    };
  }, [room, currentCredential]);

  return (
    <main className="page-shell">
      <header className="topbar">
        <button className="wordmark" onClick={returnHome} disabled={loading} aria-label="SED home">
          <span className="wordmark-icon" aria-hidden="true">✳</span>
          <span>sed<span className="wordmark-period">.</span></span>
        </button>
        <div className="topbar-actions">
          {screen !== "home" && (
            <span className={`connection-pill ${connection}`}>
              <span className="connection-dot" />
              {connection === "connected" ? "Live game" : "Reconnecting"}
            </span>
          )}
          <button className="how-link" onClick={() => document.getElementById("how-to-play")?.scrollIntoView({ behavior: "smooth" })}>
            <CircleHelp size={17} strokeWidth={2.2} />
            <span>How to play</span>
          </button>
        </div>
      </header>

      {screen === "home" && (
        <>
          <section className="hero" id="home">
            <div className="hero-copy">
              <motion.div className="eyebrow" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }}>
                <Sparkles size={14} fill="currentColor" />
                A little nostalgia. A lot of chaos.
              </motion.div>
              <motion.h1 initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.08 }}>
                Ready, set,
                <span className="title-last-line"> say <span className="sed-word">SED!</span></span>
              </motion.h1>
              <motion.p className="hero-description" initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.16 }}>
                One favourite becomes three matching cards. A shuffled hand. One sneaky pass.
                Match three and be the first to call it!
              </motion.p>
              <motion.div className="mode-buttons" initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.25 }}>
                <button className="button button-primary" onClick={() => setDialog("create")}>
                  <UsersRound size={19} /> Create a room <ArrowRight className="button-arrow" size={18} />
                </button>
                <button className="button button-secondary" onClick={() => setDialog("join")}>
                  <ArrowRight size={18} /> Join with a code <ChevronRight className="button-arrow" size={18} />
                </button>
                <button className="button button-secondary" onClick={() => setDialog("local")}>
                  <Gamepad2 size={19} /> Play on same device <ChevronRight className="button-arrow" size={18} />
                </button>
              </motion.div>
              <div className="social-proof">
                <div className="avatar-stack" aria-hidden="true"><span>🧑🏽</span><span>👩🏻</span><span>👨🏾</span><span>👩🏽</span></div>
                <p><strong>Better with your people.</strong> 3–8 players</p>
              </div>
            </div>

            <motion.div className="game-art" aria-label="Illustration of colourful paper cards: mango, tiger, and football" initial={{ opacity: 0, scale: 0.92, rotate: 2 }} animate={{ opacity: 1, scale: 1, rotate: 0 }} transition={{ delay: 0.12, type: "spring", stiffness: 90 }}>
              <span className="art-spark art-spark-one">✦</span><span className="art-spark art-spark-two">✳</span><span className="art-spark art-spark-three">✦</span>
              <div className="paper-card card-back card-back-one"><span>✿</span></div>
              <div className="paper-card card-back card-back-two"><span>★</span></div>
              <div className="paper-card card-feature"><span className="card-tape" /><span className="card-emoji">🥭</span><span className="card-label">MANGO</span></div>
              <div className="paper-card card-small card-small-top"><span className="card-emoji">🐯</span><span className="card-label">TIGER</span></div>
              <div className="paper-card card-small card-small-bottom"><span className="card-emoji">⚽</span><span className="card-label">GOAL!</span></div>
              <div className="sed-stamp"><span>3 MATCHES</span><strong>SED!</strong></div>
              <span className="doodle-heart" aria-hidden="true"><Heart size={30} /></span>
            </motion.div>
            <a className="scroll-cue" href="#how-to-play"><span>THE GAME IN A NUTSHELL</span><ArrowDown size={16} /></a>
          </section>
          <section className="how-section" id="how-to-play">
            <div className="section-heading">
              <span className="section-kicker">OLD-SCHOOL FUN, NEW-SCHOOL CREW</span>
              <h2>Three matches. One tap. <span>First place!</span></h2>
            </div>
            <div className="steps-grid">
              <article className="step-card step-yellow"><span className="step-number">01</span><span className="step-illustration">💭</span><h3>Pick one fave</h3><p>Choose your own category and favourite. It becomes three matching cards.</p></article>
              <article className="step-card step-lilac"><span className="step-number">02</span><span className="step-illustration">🃏</span><h3>Shuffle &amp; pass</h3><p>Cards get mixed up and dealt out. Pass one card along and see what lands in your hand.</p></article>
              <article className="step-card step-peach"><span className="step-number">03</span><span className="step-illustration">🏆</span><h3>Match three. Call SED!</h3><p>Got three of a kind? Tap SED before anyone else and claim your spot on the leaderboard.</p></article>
            </div>
            <div className="bottom-note"><span className="note-icon">✳</span><span>It doesn’t matter whose favourite it was. If you have three matching cards, you can call SED!</span></div>
          </section>
          <footer className="footer"><span className="footer-brand">✳ sed.</span><span>Made for game nights, cousins &amp; chaos.</span><a className="developer-credit" href="https://www.linkedin.com/in/thiru-x" target="_blank" rel="noreferrer">Developer: <strong>Thiru</strong> · Student ↗</a><span className="footer-right">A little Tamil Nadu nostalgia <span>♥</span></span></footer>
        </>
      )}

      {screen === "lobby" && room && (
        <motion.section className="game-shell lobby-shell" initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }}>
          <button className="back-link" onClick={returnHome} disabled={loading}><ArrowLeft size={16} /> Leave room</button>
          <div className="lobby-heading">
            <div><span className="section-kicker">THE TABLE IS OPEN</span><h1>Game night<span className="sed-word">!</span></h1><p>Pick your own category and favourite, get three cards, and get ready to pass.</p></div>
            <div className="room-invite-tools">
              <button className="room-code-card" onClick={copyRoomCode} aria-label="Copy room code">
                <span>ROOM CODE</span><strong>{room.code}</strong><small>{copied ? <><Check size={12} /> Copied</> : <><Copy size={12} /> Tap to copy</>}</small>
              </button>
              {isHost && room.mode === "multiplayer" && (
                <button className="invite-link-button" onClick={copyInviteLink}>
                  {inviteCopied ? <Check size={15} /> : <Link2 size={15} />}
                  {inviteCopied ? "Invite link copied" : "Copy invite link"}
                </button>
              )}
            </div>
          </div>
          <div className="lobby-grid">
            <section className="game-panel player-panel">
              <div className="panel-heading"><div><span className="section-kicker">THE CREW</span><h2>Players <span>{room.players.length}/8</span></h2></div><span className="table-status"><i /> Lobby open</span></div>
              <div className="player-list">
                {room.players.map((player, index) => (
                  <motion.div className="player-row" key={player.id} layout>
                    <span className={`player-avatar avatar-${index % 5}`}>{player.avatar}</span>
                    <span className="player-details">
                      <span className="player-name">{player.name}{player.id === room.host_id && <small>HOST</small>}</span>
                      <span className="player-selection">
                        {player.has_favorites
                          ? `${categoryEmojis[player.category ?? "Animal"]} ${player.category} · ${player.favorite}`
                          : "No pick yet"}
                      </span>
                    </span>
                    <span className={`ready-label ${player.ready ? "is-ready" : ""}`}>{player.ready ? <><Check size={13} /> Ready</> : player.has_favorites ? "Not ready" : "Choosing faves"}</span>
                    {isHost && player.id !== room.host_id && (
                      <button className="remove-player-button" onClick={() => removePlayer(player.id, player.name)} aria-label={`Remove ${player.name}`} title={`Remove ${player.name}`}>
                        <UserMinus size={15} />
                      </button>
                    )}
                  </motion.div>
                ))}
                {room.players.length < 3 && <div className="invite-note"><UsersRound size={17} /><span>Invite at least {3 - room.players.length} more player{3 - room.players.length === 1 ? "" : "s"} to start.</span></div>}
              </div>
              {isHost && (
                <div className="host-controls">
                  <div className="direction-control">
                    <span>Pass direction</span>
                    <div className="direction-switch">
                      <button className={room.direction === "clockwise" ? "selected" : ""} onClick={() => changeDirection("clockwise")}>↻ Clockwise</button>
                      <button className={room.direction === "anticlockwise" ? "selected" : ""} onClick={() => changeDirection("anticlockwise")}>↺ Anticlockwise</button>
                    </div>
                  </div>
                </div>
              )}
            </section>
            <section className="game-panel selection-panel">
              {needsFavorites ? (
                <>
                  <div className="panel-heading"><div><span className="section-kicker">{room.mode === "local" ? "PASS THE DEVICE" : "YOUR TURN TO PICK"}</span><h2>{room.mode === "local" ? `Fave for ${room.players.find((player) => player.id === currentCredential?.player_id)?.name}` : editingFavorite ? "Change your pick" : "Pick one fave"}</h2></div><span className="pick-count">1 pick · 3 cards</span></div>
                  {room.mode === "local" && <p className="private-note"><LockKeyhole size={15} /> Only this player should look at the screen.</p>}
                  <label className="category-control selection-category-control">
                    <span>Your category</span>
                    <select value={favoriteCategory} onChange={(event) => setFavoriteCategory(event.target.value as Category)} disabled={loading}>
                      {categories.map((category) => <option key={category} value={category}>{categoryEmojis[category]} {category}</option>)}
                    </select>
                  </label>
                  <label className="single-favorite-field"><span>Your favourite {favoriteCategory.toLowerCase()}</span><input value={favoriteValue} maxLength={32} onChange={(event) => setFavoriteValue(event.target.value)} placeholder={favoriteCategory === "Custom" ? "Type your own favourite" : `Enter a ${favoriteCategory.toLowerCase()} you love`} /><small>We’ll make three matching cards from this one pick.</small></label>
                  <button className="button button-primary wide-button" disabled={loading || !favoriteValue.trim()} onClick={submitFavorites}>
                    {loading ? <LoaderCircle className="spin" size={18} /> : <Check size={18} />}
                    {room.mode === "local" ? "Save & pass device" : editingFavorite ? "Update my pick" : "Save my pick"}
                  </button>
                </>
              ) : (
                <div className="waiting-panel">
                  <span className="waiting-emoji">{chosenPlayers === room.players.length && room.players.length >= 3 ? "🎉" : "📝"}</span>
                  <span className="section-kicker">{room.mode === "local" ? "ALL PICKS ARE PRIVATE" : "NICE PICKS"}</span>
                  <h2>{chosenPlayers === room.players.length && room.players.length >= 3 ? "The crew is ready!" : "Waiting on the crew"}</h2>
                  <p>{room.mode === "local" ? "Everyone’s favourites are locked in. The host can deal the cards." : "Your picks are saved. Ready up when you’re set."}</p>
                  {room.mode === "multiplayer" && !room.players.find((player) => player.id === currentCredential?.player_id)?.ready && (
                    <button className="button button-primary wide-button" onClick={toggleReady}><Check size={17} /> I’m ready</button>
                  )}
                  {room.players.find((player) => player.id === currentCredential?.player_id)?.has_favorites && room.status === "lobby" && (
                    <button
                      className="selection-edit-button"
                      onClick={() => {
                        setFavoriteValue(selfPlayer?.favorite ?? "");
                        setFavoriteCategory(selfPlayer?.category ?? room.category);
                        setEditingFavorite(true);
                      }}
                    >
                      Change your category or favourite
                    </button>
                  )}
                  {room.mode === "local" && credentials.some((credential) => !room.players.find((player) => player.id === credential.player_id)?.has_favorites) && (
                    <p className="private-note"><LockKeyhole size={15} /> Pass the device to the next player to pick.</p>
                  )}
                </div>
              )}
            </section>
          </div>
          <div className="start-bar">
            <span>{chosenPlayers} of {room.players.length} players ready</span>
            {isHost ? (
              <button className="button button-primary" disabled={loading || room.players.length < 3 || chosenPlayers !== room.players.length} onClick={startGame}>
                {loading ? <LoaderCircle className="spin" size={18} /> : <Sparkles size={18} />} Deal the cards
              </button>
            ) : <span className="host-waiting">The host will start the game when everyone’s ready.</span>}
          </div>
        </motion.section>
      )}

      {screen === "game" && room && (
        <motion.section className="game-arena-shell" initial={{ opacity: 0 }} animate={{ opacity: 1 }}>
          <div className="arena-toolbar">
            <button className="arena-back" onClick={returnHome} disabled={loading}><ArrowLeft size={16} /> Leave table</button>
            <div className="arena-brand"><span>✳</span> SED <small>ROOM {room.code}</small></div>
            <div className="arena-tools">
              <span className="arena-round">ROUND <strong>{room.round}</strong></span>
              <button className="arena-sound" onClick={() => setSoundOn((enabled) => !enabled)} aria-label={soundOn ? "Mute game sounds" : "Enable game sounds"}>
                {soundOn ? <Volume2 size={17} /> : <VolumeX size={17} />}
              </button>
            </div>
          </div>

          <div className="arena-status-line">
            <div className={`arena-turn-indicator ${isMyTurn ? "my-turn" : ""}`}>
              <span className="arena-turn-light" />
              <span className="arena-turn-avatar">{currentPlayer?.avatar ?? "✳"}</span>
              <span className="arena-turn-copy">
                <strong>{isMyTurn ? "YOUR TURN" : `${currentPlayer?.name ?? "Waiting"}’S TURN`}</strong>
                <small>{isMyTurn ? "Choose a card to pass" : "Passing in progress"}</small>
              </span>
            </div>
            <span className="arena-event-message">{room.last_event?.message ?? "Pass one card. Match three. Call SED!"}</span>
            <div className="arena-game-meta">
              <span>ROUND {room.round}</span>
              <span className="arena-direction">{room.direction === "clockwise" ? "↻" : "↺"} {room.direction}</span>
            </div>
          </div>

          <div className="arena-table">
            <div className="arena-table-grain" aria-hidden="true" />
            {opponents.map((player, index) => {
              const compactTwoPlayerTable = opponents.length === 2 && window.innerWidth <= 480;
              const angle = (-165 + (150 * (index + 1)) / (opponents.length + 1)) * (Math.PI / 180);
              const horizontalRadius = opponents.length <= 2 ? 60 : 43;
              const left = compactTwoPlayerTable ? (index === 0 ? 19 : 81) : 50 + Math.cos(angle) * horizontalRadius;
              const top = compactTwoPlayerTable ? 22 : 50 + Math.sin(angle) * 35;
              const rank = room.rankings.find((entry) => entry.player_id === player.id);
              return (
                <ArenaPlayerSeat
                  key={player.id}
                  player={player}
                  active={player.id === room.current_turn}
                  rankPosition={rank?.position}
                  isHost={player.id === room.host_id}
                  style={{ left: `${left}%`, top: `${top}%` }}
                />
              );
            })}
            {selfPlayer && (
              <ArenaPlayerSeat
                player={selfPlayer}
                active={selfPlayer.id === room.current_turn}
                rankPosition={room.rankings.find((entry) => entry.player_id === selfPlayer.id)?.position}
                isHost={selfPlayer.id === room.host_id}
                isSelf
                style={{ left: "19%", top: "75%" }}
              />
            )}

            <div className="arena-center">
              <span className="arena-orbit orbit-one" aria-hidden="true" />
              <span className="arena-orbit orbit-two" aria-hidden="true" />
              <div className="arena-piles">
                <div className="arena-pile">
                  <motion.div className="sed-deck" animate={{ y: [0, -4, 0], rotate: [-5, -2, -5] }} transition={{ duration: 3.6, repeat: Infinity, ease: "easeInOut" }}>
                    <div className="sed-deck-back"><span>✳</span><strong>SED</strong><small>PASS ONE CARD</small></div>
                    <span className="deck-count">{room.players.reduce((total, player) => total + player.hand_count, 0)}</span>
                  </motion.div>
                  <span className="arena-pile-label">CARDS IN HANDS</span>
                </div>
                <div className="arena-passing-mark" aria-hidden="true">
                  <span>↻</span>
                  <small>PASS<br />AROUND</small>
                </div>
                <div className="arena-pile">
                  <motion.div className="sed-matched-stack" animate={{ y: [0, -2, 0], rotate: [4, 1, 4] }} transition={{ duration: 3.2, repeat: Infinity, ease: "easeInOut" }}>
                    <span className="sed-matched-card matched-card-back" />
                    <span className="sed-matched-card matched-card-mid" />
                    <span className="sed-matched-card matched-card-front"><i>✳</i><strong>SED!</strong><small>3 MATCH</small></span>
                  </motion.div>
                  <span className="arena-pile-label">SED WINS · {room.rankings.length}</span>
                </div>
              </div>
              {room.rankings.length > 0 && (
                <div className="arena-finishers">
                  <Crown size={13} />
                  {room.rankings.map((rank) => <span key={rank.player_id}>#{rank.position} {rank.name}</span>)}
                </div>
              )}
            </div>
          </div>

          <section className="hand-dock">
            {room.mode === "local" && !privateViewOpen ? (
              <div className="arena-private">
                <LockKeyhole size={21} />
                <div><strong>Pass the device to {currentPlayer?.name ?? "the next player"}</strong><span>Keep your cards private from the rest of the crew.</span></div>
                <button className="button button-primary" onClick={() => setPrivateViewOpen(true)}><EyeIcon /> Reveal hand</button>
              </div>
            ) : (
              <>
                <div className="hand-dock-heading">
                  <div><span className="hand-turn-emoji">{room.mode === "local" ? currentPlayer?.avatar : "🃏"}</span><strong>{room.mode === "local" ? currentPlayer?.name : "Your hand"}</strong><small>{room.hand.length} cards</small></div>
                  {room.mode === "multiplayer" && !isMyTurn && <span className="wait-turn-label">Waiting for {currentPlayer?.name ?? "next player"}</span>}
                </div>
                <div className="arena-hand-cards">
                  {room.hand.map((card, index) => (
                    <GameCard
                      key={card.id}
                      card={card}
                      index={index}
                      fanRotation={(index - (room.hand.length - 1) / 2) * 5}
                      selected={selectedCard === card.id}
                      onSelect={() => setSelectedCard(card.id)}
                      disabled={!isMyTurn}
                      marker={sedHand.matchingIds.has(card.id) ? "matching" : sedHand.extraIds.has(card.id) ? "extra" : undefined}
                    />
                  ))}
                  {room.hand.length === 0 && <p className="empty-hand">No cards left in your hand.</p>}
                </div>
                <div className="arena-actions">
                  <button className="button arena-pass-button" disabled={!selectedCard || !isMyTurn} onClick={passCard}><ArrowRight size={17} /> Pass selected card</button>
                  <button className="button arena-sed-button" disabled={!sedHand.eligible} onClick={callSed}><Sparkles size={17} /> Call SED!</button>
                </div>
                <p className={`sed-eligibility-message ${sedHand.eligible ? "is-eligible" : ""}`} role="status" aria-live="polite">
                  {sedHand.message}
                </p>
              </>
            )}
          </section>
          <div className="arena-footer"><span><span className="connection-dot" /> LIVE TABLE</span><span>One favourite · Three cards · One SED</span></div>
        </motion.section>
      )}

      {screen === "results" && room && (
        <motion.section className="game-shell results-shell" initial={{ opacity: 0, scale: 0.96 }} animate={{ opacity: 1, scale: 1 }}>
          <div className="confetti" aria-hidden="true">{Array.from({ length: 28 }, (_, index) => <i key={index} style={{ left: `${(index * 37) % 100}%`, animationDelay: `${(index % 9) * 0.17}s`, background: ["#ff684d", "#ffd166", "#86c9a2", "#a58bd3", "#61b7cb"][index % 5] }} />)}</div>
          <span className="results-trophy">🏆</span>
          <span className="section-kicker">GAME NIGHT, MADE</span>
          <h1>That’s a wrap<span className="sed-word">!</span></h1>
          <p className="results-subtitle">Every card passed. Every place earned. Look at this crew!</p>
          <div className="leaderboard">
            {room.rankings.map((rank, index) => <motion.div className={`leader-row rank-${rank.position}`} key={rank.player_id} initial={{ opacity: 0, x: -12 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: index * 0.12 }}>
              <span className="rank-medal">{rank.position === 1 ? "🥇" : rank.position === 2 ? "🥈" : rank.position === 3 ? "🥉" : `${rank.position}`}</span>
              <span className="leader-name">{rank.name}</span><span className="leader-place">{rank.position === 1 ? "SED champion!" : `Place ${rank.position}`}</span>
            </motion.div>)}
          </div>
          <div className="results-actions">
            {isHost && <button className="button button-primary" onClick={restartGame} disabled={loading}><RotateCcw size={17} /> Play again</button>}
            <button className="button button-secondary" onClick={returnHome}>Back home</button>
          </div>
        </motion.section>
      )}

      {error && <motion.div className="error-toast" role="alert" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}>
        <span>{error}</span><button onClick={() => setError("")} aria-label="Dismiss error"><X size={17} /></button>
      </motion.div>}

      <AnimatePresence>
        {dialog && (
          <motion.div className="dialog-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onMouseDown={(event) => { if (event.target === event.currentTarget) setDialog(null); }}>
            <motion.section className="coming-dialog game-dialog" role="dialog" aria-modal="true" aria-labelledby="dialog-title" initial={{ opacity: 0, y: 18, scale: 0.96 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 12, scale: 0.97 }}>
              <button className="dialog-close" onClick={() => setDialog(null)} aria-label="Close"><X size={19} /></button>
              <span className="dialog-emoji" aria-hidden="true">{dialog === "join" ? "🫶" : dialog === "local" ? "🎲" : "🎉"}</span>
              <span className="dialog-kicker">LET’S PLAY</span>
              <h2 id="dialog-title">{dialog === "join" ? "Join the table" : dialog === "local" ? "Pass & play" : "Start a new game"}</h2>
              <p>{dialog === "join" ? "Enter the room code your friend shared." : dialog === "local" ? "One device, all your favourite people." : "Pick a name. We’ll deal you in."}</p>
              <div className="dialog-fields">
                <label>Your name<input autoFocus maxLength={24} value={playerName} onChange={(event) => setPlayerName(event.target.value)} placeholder="e.g. Mango fan" /></label>
                <fieldset className="avatar-picker"><legend>Pick an avatar</legend>{avatars.map((option) => <button type="button" key={option} className={avatar === option ? "selected" : ""} onClick={() => setAvatar(option)} aria-label={`Choose ${option}`} aria-pressed={avatar === option}>{option}</button>)}</fieldset>
                {dialog === "join" && <label>Room code<input maxLength={5} value={joinCode} onChange={(event) => setJoinCode(event.target.value.toUpperCase())} placeholder="e.g. K7M2P" /></label>}
                {dialog === "local" && <label>Other players <small>Separate names with commas. 2–7 extra players.</small><textarea value={localNames} onChange={(event) => setLocalNames(event.target.value)} placeholder="Ari, Bo, Cleo" rows={2} /></label>}
              </div>
              <button className="button button-primary dialog-button" disabled={loading || !playerName.trim() || (dialog === "join" && !joinCode.trim())} onClick={enterRoom}>
                {loading ? <LoaderCircle className="spin" size={17} /> : null}{dialog === "join" ? "Join game" : dialog === "local" ? "Set up the table" : "Create room"}<ArrowRight size={16} />
              </button>
            </motion.section>
          </motion.div>
        )}
      </AnimatePresence>
    </main>
  );
}

function ArenaPlayerSeat({
  player,
  active,
  rankPosition,
  isHost,
  isSelf = false,
  style,
}: {
  player: Player;
  active: boolean;
  rankPosition?: number;
  isHost: boolean;
  isSelf?: boolean;
  style: CSSProperties;
}) {
  return (
    <motion.div
      className={`arena-seat ${active ? "seat-active" : ""} ${!player.active ? "seat-finished" : ""} ${isSelf ? "seat-self" : ""}`}
      style={style}
      initial={{ opacity: 0 }}
      animate={{ opacity: player.active ? 1 : 0.64 }}
      transition={{ type: "spring", stiffness: 220, damping: 20 }}
    >
      <span className="seat-avatar">{player.avatar}{active && <i />}</span>
      <span className="seat-info">
        <strong className="seat-name">{player.name}</strong>
        <span className="seat-cards">
          {rankPosition ? `PLACE ${rankPosition}` : `${player.hand_count} CARDS`}
          {isHost && <small>HOST</small>}
        </span>
      </span>
      {!rankPosition && (
        <span className="seat-hand-fan" aria-hidden="true">
          {Array.from({ length: Math.min(player.hand_count, 4) }, (_, index) => (
            <i key={index} style={{ left: `${index * 7}px`, rotate: `${(index - 1.5) * 8}deg` }} />
          ))}
        </span>
      )}
    </motion.div>
  );
}

function GameCard({ card, index, fanRotation, selected, onSelect, disabled, marker }: { card: Card; index: number; fanRotation: number; selected: boolean; onSelect: () => void; disabled: boolean; marker?: "matching" | "extra" }) {
  return (
    <motion.button className={`hand-card ${selected ? "is-selected" : ""} ${marker === "matching" ? "is-sed-match" : ""} ${marker === "extra" ? "is-extra-card" : ""}`} style={{ zIndex: selected ? 20 : index + 1 }} onClick={onSelect} disabled={disabled} initial={{ opacity: 0, y: 24, rotate: fanRotation + (index % 2 ? 3 : -3) }} animate={{ opacity: 1, y: 0, rotate: selected ? 0 : fanRotation }} whileHover={disabled ? undefined : { y: -12, scale: 1.04, rotate: fanRotation * 0.5 }} transition={{ type: "spring", stiffness: 240, damping: 22, delay: index * 0.045 }} aria-pressed={selected}>
      <span className={`hand-card-category ${marker ? `is-${marker}` : ""}`}>
        {marker === "matching" ? "MATCH" : marker === "extra" ? "PASS THIS" : card.category}
      </span>
      <span className="hand-card-emoji">{card.emoji}</span><strong>{card.value}</strong><span className="hand-card-select">{selected ? <Check size={14} /> : "Tap to pass"}</span>
    </motion.button>
  );
}

function EyeIcon() {
  return <LockKeyhole size={17} />;
}

export default App;
