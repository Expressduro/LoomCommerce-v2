"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  CheckCircle2,
  ExternalLink,
  Globe,
  Headphones,
  Loader2,
  MessageSquare,
  Mic,
  MicOff,
  Scale,
  Send,
  ShieldAlert,
  Sparkles,
  Square,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  Volume2,
  VolumeX,
} from "lucide-react";
import { API_URL, ProductItem, UserInfo, apiFetch } from "@/lib/api";

function ProductArt({item}: {item: ProductItem}) {
  const [broken,setBroken] = useState(false);
  const fill=({White:"#fffdf5",Navy:"#314878",Black:"#28333c",Olive:"#767e46",Red:"#ce5945"} as Record<string,string>)[item.colour] || "#c1c9ca";
  const accent=["#ecab67","#439584","#7183bf","#ce8271"][Math.abs(item.id)%4];
  if (!broken && item.image_url?.startsWith("https://")) {
    return <img alt={item.name} loading="lazy" referrerPolicy="no-referrer" src={item.image_url} onError={()=>setBroken(true)} className="mb-3 h-40 w-full rounded-xl bg-slate-50 object-contain"/>;
  }
  if (!item.image_url?.startsWith("data:")) return <p className="mb-3 rounded-lg bg-slate-50 p-4 text-xs">Photo unavailable · Open the seller listing</p>;
  return <svg role="img" aria-label={item.name} className="mb-2 h-24 w-full rounded-lg" viewBox="0 0 220 108" style={{backgroundColor:accent+"23"}}>
    <circle cx="111" cy="54" r="45" fill={accent} opacity=".16"/>
    <ellipse cx="110" cy="91" rx="65" ry="5" fill="#243641" opacity=".08"/>
    <g stroke="#283f49" strokeWidth="1.7" strokeLinejoin="round" strokeLinecap="round" fill={fill}>
    {item.category==="Footwear" ? <g transform="rotate(-8 110 54)">
      <path d="M38 69L45 30Q60 46 78 39L87 27L128 53Q144 62 166 63Q184 65 184 78H40Z"/>
      <path d="M38 68Q85 72 123 75Q164 80 185 73L184 82Q167 91 114 85L38 78Z" fill="#fff"/>
      <path d="M44 48L78 65L127 56L82 73L40 65Z" fill={accent}/>
      <path d="M80 46L91 35M90 51L101 41M101 55L111 47M146 74L155 62" fill="none" strokeWidth="3"/>
    </g> : item.name.includes("Socks") ? [0,32].map(offset=><g key={offset} transform={"translate("+offset+" 0)"}><path d="M67 18H98V61L118 68Q128 83 112 87L72 76Q61 73 67 54Z"/><path d="M68 29H97M68 36H97" stroke={accent} strokeWidth="4"/></g>) :
    item.category==="Apparel" ? <><path d="M93 15Q110 31 127 15L161 32L149 51L136 44V91H84V44L71 51L59 32Z"/><path d="M86 56H134V66H86Z" fill={accent}/></> :
    <><path d="M75 65V49A35 35 0 0 1 145 49V65" fill="none" strokeWidth="7"/><rect x="67" y="49" width="22" height="37" rx="10"/><rect x="131" y="49" width="22" height="37" rx="10"/></>}
    </g>
  </svg>;
}

function renderInlineBold(text: string): React.ReactNode {
  const parts = text.split(/(\*\*[^*]+\*\*|\[[^\]]+\]\(https?:\/\/[^)]+\))/g);
  return parts.map((part, idx) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return (
        <strong key={idx} className="font-semibold">
          {part.slice(2, -2)}
        </strong>
      );
    }
    const linkMatch = part.match(/^\[([^\]]+)\]\((https?:\/\/[^)]+)\)$/);
    if (linkMatch) {
      return (
        <a
          key={idx}
          href={linkMatch[2]}
          target="_blank"
          rel="noopener noreferrer"
          className="font-medium text-teal-700 underline hover:text-teal-900"
        >
          {linkMatch[1]}
        </a>
      );
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

function FormattedMessage({ text }: { text: string }) {
  if (!text) return <span>...</span>;
  const lines = text.split("\n");
  const blocks: React.ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    if (line.trim().startsWith("|") && i + 1 < lines.length && /^\|[\s:-]+\|/.test(lines[i + 1].trim())) {
      const parseRow = (r: string) =>
        r
          .trim()
          .replace(/^\|/, "")
          .replace(/\|$/, "")
          .split("|")
          .map((c) => c.trim());
      const headers = parseRow(line);
      i += 2; // skip header & separator
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        rows.push(parseRow(lines[i]));
        i += 1;
      }
      blocks.push(
        <div key={`tbl-${i}`} className="my-2 overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="min-w-full border-collapse text-left text-xs">
            <thead className="bg-slate-100 text-slate-700">
              <tr>
                {headers.map((h, hi) => (
                  <th key={hi} className="border-b border-slate-200 px-2.5 py-1.5 font-semibold">
                    {renderInlineBold(h)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, ri) => (
                <tr key={ri} className="border-b border-slate-100 last:border-0">
                  {r.map((cell, ci) => (
                    <td key={ci} className="px-2.5 py-1.5 text-slate-800">
                      {renderInlineBold(cell)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    if (/^[\s]*[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^[\s]*[-*]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^[\s]*[-*]\s+/, ""));
        i += 1;
      }
      blocks.push(
        <ul key={`ul-${i}`} className="my-1 list-disc space-y-0.5 pl-4">
          {items.map((it, idx) => (
            <li key={idx}>{renderInlineBold(it)}</li>
          ))}
        </ul>
      );
      continue;
    }

    blocks.push(
      <div key={`ln-${i}`} className={line.trim() === "" ? "h-2" : ""}>
        {renderInlineBold(line)}
      </div>
    );
    i += 1;
  }

  return <div className="space-y-1 leading-relaxed">{blocks}</div>;
}

type SavedChat={id:number;summary:string;messages:number;updated_at:string;channel:string};
interface ChatMessage {
  id: string;
  turnId?: number;
  role: "customer" | "assistant";
  channel: "chat" | "voice";
  text: string;
  products?: ProductItem[];
  knowledgeIds?: number[];
  isFallback?: boolean;
  feedback?: "up" | "down";
  progress?: string;
  catalogError?: boolean;
  storeLinks?: Record<string,string>;
  toolsUsed?: string[];
  topicChanged?: boolean;
  latencyMs?: number;
}

type VoiceState = "idle" | "listening" | "thinking" | "speaking";

export default function CustomerConciergePage() {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserInfo | null>(null);
  const [authMode, setAuthMode] = useState<"login" | "register">("login");
  const [tenantId, setTenantId] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [authError, setAuthError] = useState("");

  const [conversationId, setConversationId] = useState<number | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [locale, setLocale] = useState<"en-IN" | "hinglish" | "hi-IN">("en-IN");
  const [catalogNote,setCatalogNote]=useState("Checking seller availability…");
  const [catalog, setCatalog] = useState<ProductItem[]>([]);
  const [selectedProduct, setSelectedProduct] = useState<ProductItem | null>(null);
  const [compareIds, setCompareIds] = useState<number[]>([]);
  const [statusBanner, setStatusBanner] = useState("");

  // Voice input and playback
  const [voiceRepliesEnabled, setVoiceRepliesEnabled] = useState(true);
  const [voiceState, setVoiceState] = useState<VoiceState>("idle");
  const [recordingMic, setRecordingMic] = useState(false);
  const [voiceError, setVoiceError] = useState("");

  const wsRef = useRef<WebSocket | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const activeAudioRef = useRef<HTMLAudioElement | null>(null);
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  const [totpCode, setTotpCode] = useState("");
  const [access, setAccess] = useState<{webSearch:boolean; stores:string[]; onlineAdvice:boolean; demo:boolean; auth0?:boolean; samples:boolean; microphone:boolean; localEnglish:boolean; voiceInput:string; voiceOutput:string; sso:boolean; shopper:string; staff:string} | null>(null);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    let live = true;
    localStorage.removeItem("loom_web_token");
    const reason = new URLSearchParams(location.search).get("auth");
    if (reason) setAuthError(reason === "mfa" ? "Use your password and authenticator code." : "Single sign-on failed. Check your account or use your password.");
    async function restore() {
      try {
        const config = await apiFetch<NonNullable<typeof access>>("/api/v1/auth/options", null);
        if (!live) return;
        setAccess(config);
        if(new URLSearchParams(location.search).has("auth")) setAuthError("Google sign-in was not completed. Try again or use your shopper account.");
        if (config.demo) {
          setTenantId("demo-store");
          if(!config.auth0){setEmail("priya@loom.demo");
          setPassword("shopper-demo-pass-2026");}
        }
        const account = await apiFetch<UserInfo>("/api/v1/auth/me", null).catch(() => null);
        if (live && account) {
          setToken("session");
          setUser(account);

        }
      } catch {
        if (live) setAuthError("Store API unavailable. Check your connection and refresh.");
      } finally {
        if (live) setReady(true);
      }
    }
    void restore();
    return () => { live = false; };
  }, []);

  useEffect(() => {
    if (!token) return;
    apiFetch<{ products: ProductItem[] }>("/api/v1/products?limit=18", token)
      .then((res) => {setCatalog(res.products); setCatalogNote(res.products.length ? "" : "No matching products available.");})
      .catch(() => setCatalogNote("Catalog unavailable. Refresh to retry."));
  }, [token]);

  useEffect(() => {
    const feed=chatEndRef.current?.parentElement;
    if (feed) feed.scrollTop=feed.scrollHeight;
  }, [messages, streaming]);

  async function handleAuth(e: React.FormEvent) {
    e.preventDefault();
    setAuthError("");
    try {
      const endpoint = authMode === "login" ? "/api/v1/auth/login" : "/api/v1/auth/register";
      const res = await apiFetch<{ destination: string; user: UserInfo }>(endpoint, null, {
        method: "POST",
        body: JSON.stringify({ tenant_id: tenantId, email, password, totp_code: totpCode || null, role: "customer" }),
      });
      if (res.destination !== location.origin) {
        location.replace(res.destination);
        return;
      }
      setPassword("");
      setTotpCode("");
      setToken("session");
      setUser(res.user);
    } catch (err: any) {
      setAuthError(err.message || "Authentication failed");
    }
  }

  function discardRecording() {
    const recorder=mediaRecorderRef.current;
    if (!recorder) return;
    recorder.onstop=null;
    if (recorder.state!=="inactive") recorder.stop();
    recorder.stream.getTracks().forEach(t=>t.stop());
    mediaRecorderRef.current=null;
  }
  useEffect(()=>()=>discardRecording(), []);
  async function logout() {
    discardRecording();
    setRecordingMic(false);
    try {
      await apiFetch("/api/v1/auth/logout", token, {method: "POST"});
      location.replace(location.origin);
    } catch {
      window.alert("Sign out failed. Check your connection and retry.");
    }
  }

  async function sendChat(textOverride?: string) {
    const text = (textOverride ?? input).trim();
    if (!text || !token || streaming || recordingMic || voiceState==="thinking") return;
    if (!textOverride) setInput("");

    const userMsgId = `u-${Date.now()}`;
    const assistantMsgId = `a-${Date.now() + 1}`;
    setMessages((prev) => [
      ...prev,
      { id: userMsgId, role: "customer", channel: "chat", text },
      { id: assistantMsgId, role: "assistant", channel: "chat", progress:"Checking your question…", text: "" },
    ]);
    setStreaming(true);

    try {
      const res = await fetch(`${API_URL}/api/v1/chat/stream`, {
        credentials: "include",
        method: "POST",
        headers: {
          "Content-Type": "application/json",

        },
        body: JSON.stringify({
          conversation_id: conversationId,
          message: text,
          channel: "chat",
          locale,
          selected_product_id: selectedProduct?.id ?? null,
        }),
      });
      if (res.status === 401) location.reload();
      if (!res.ok || !res.body) {
        throw new Error(`Stream error HTTP ${res.status}`);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split("\n\n");
        buffer = parts.pop() || "";
        for (const chunk of parts) {
          const line = chunk.trim();
          if (!line.startsWith("data:")) continue;
          const ev = JSON.parse(line.slice(5).trim());
          if (ev.type === "meta" && ev.conversation_id) {
            setConversationId(ev.conversation_id);
          } else if(ev.type==="progress"){
            setMessages(prev=>prev.map(m=>m.id===assistantMsgId?{...m,progress:ev.message}:m));
          } else if (ev.type === "token") {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId ? { ...m, text: m.text + ev.delta } : m
              )
            );
          } else if (ev.type === "tool") {
            if(ev.tool==="search_products"){setShowCollection(false);setSelectedProduct(null);setCompareIds([]);}
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId
                  ? { ...m, catalogError: m.catalogError || (ev.tool==="search_products" && ev.status==="error"), toolsUsed: [...(m.toolsUsed || []), ev.tool] }
                  : m
              )
            );
          } else if (ev.type === "products") {
            setShowCollection(false);
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId ? { ...m, products: ev.products } : m
              )
            );
          } else if (ev.type === "done" && ev.turn) {
            setConversationId(ev.turn.conversation_id);
            if(ev.turn.topic_changed || ev.turn.products?.length){setSelectedProduct(null);setCompareIds([]);setStatusBanner("");}
            if (ev.turn.products?.length === 1) setSelectedProduct(ev.turn.products[0]);
            setShowCollection(false);
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId
                  ? {
                      ...m,
                      progress: undefined,
                      turnId: ev.turn.turn_id,
                      topicChanged: ev.turn.topic_changed,
                      storeLinks: ev.turn.store_links,
                      text: ev.turn.reply,
                      products: ev.turn.products?.length || m.toolsUsed?.includes("search_products") ? (ev.turn.products || []) : m.products,
                      knowledgeIds: ev.turn.knowledge_ids_used,
                      isFallback: ev.turn.is_fallback,
                      latencyMs: ev.turn.latency_ms,
                    }
                  : m
              )
            );
          }
        }
      }
    } catch (err: any) {
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantMsgId
            ? { ...m, text: `Unable to reach concierge: ${err.message}` }
            : m
        )
      );
    } finally {
      setStreaming(false);
    }
  }

  async function sendFeedback(msg: ChatMessage, rating: "up" | "down") {
    if (!token || !msg.turnId) return;
    await apiFetch(`/api/v1/turns/${msg.turnId}/feedback`, token, {
      method: "POST",
      body: JSON.stringify({ rating }),
    });
    setMessages((prev) =>
      prev.map((m) => (m.id === msg.id ? { ...m, feedback: rating } : m))
    );
  }

  async function requestHandoff(notify: boolean, turnId?: number) {
    if (!token) return;
    const res = await apiFetch<{ ticket_id: number }>("/api/v1/handoff", token, {
      method: "POST",
      body: JSON.stringify({
        conversation_id: conversationId,
        turn_id: turnId,
        reason: notify
          ? "Shopper opted in to be notified when verified policy is published."
          : "Shopper requested human support handoff after unanswered query.",
        notify_on_answer: notify,
      }),
    });
    setStatusBanner(
      notify
        ? `Saved notification opt-in (Ref #${res.ticket_id}). Staff can review your request.`
        : `Added to the support queue (Ticket #${res.ticket_id}).`
    );
  }

  const historyDialog=useRef<HTMLDialogElement>(null);
  const [savedChats,setSavedChats]=useState<SavedChat[]>([]);
  const [historyError,setHistoryError]=useState("");
  const [historyBusy,setHistoryBusy]=useState(false);
  const [nextPage,setNextPage]=useState<number|null>(null);
  const historyVersion=useRef(0);
  const cannotSwitch=streaming || recordingMic || voiceState==="thinking";
  function startFresh(){
    historyVersion.current++;
    historyDialog.current?.close();
    interruptVoice();
    setSelectedProduct(null);setShowCollection(false);setCompareIds([]);
    setConversationId(null);setMessages([]);setInput("");setStatusBanner("Started a new conversation.");
  }
  async function browseChats(cursor?:number){
    if(!token || cannotSwitch)return;
    const seq=++historyVersion.current;
    if(!cursor){setSavedChats([]);setNextPage(null);historyDialog.current?.showModal();}
    setHistoryBusy(true);setHistoryError("");
    try{
      const data=await apiFetch<{conversations:SavedChat[];next:number|null}>("/api/v1/conversations"+(cursor?"?before="+cursor:""),token,{cache:"no-store"});
      if(seq!==historyVersion.current)return;
      setSavedChats(prev=>cursor?[...prev,...data.conversations]:data.conversations);setNextPage(data.next);
    }catch{setHistoryError("Couldn’t load conversations. Close this panel and try again.");}
    finally{if(seq===historyVersion.current)setHistoryBusy(false);}
  }
  async function openChat(id:number){
    if(!token || cannotSwitch)return;
    const seq=++historyVersion.current;
    setHistoryBusy(true);setHistoryError("");
    try{
      const data=await apiFetch<{channel:"chat"|"voice";turns:Array<{id:number;role:"customer"|"assistant";text:string;knowledge_ids_used:number[];feedback?:"up"|"down"}>}>("/api/v1/conversations/"+id+"/turns",token,{cache:"no-store"});
      if(seq!==historyVersion.current || !historyDialog.current?.open)return;
      interruptVoice();setSelectedProduct(null);setCompareIds([]);setShowCollection(false);setInput("");
      setMessages(data.turns.map(t=>({id:"saved-"+t.id,turnId:t.id,role:t.role,text:t.text,channel:data.channel,knowledgeIds:t.knowledge_ids_used,feedback:t.feedback})));
      setConversationId(id);setStatusBanner("Conversation restored. Earlier prices and availability may have changed.");
      historyDialog.current.close();
    }catch{setHistoryError("Conversation unavailable. Choose another chat.");}
    finally{if(seq===historyVersion.current)setHistoryBusy(false);}
  }
  async function eraseHistory() {
    if (!token) return;
    if (!window.confirm("Delete your conversation data? This cannot be undone.")) return;
    await apiFetch("/api/v1/privacy/me", token, { method: "DELETE" });
    startFresh();setSavedChats([]);setNextPage(null);
    setStatusBanner("Your conversation history has been erased per privacy settings.");
  }

  async function playAudioChunks(chunksB64: string[], fallbackText: string) {
    if (chunksB64 && chunksB64.length > 0) {
      setVoiceState("speaking");
      let failed=false;
      for (const b64 of chunksB64) {
        await new Promise<void>((resolve) => {
          const audio = new Audio(`data:audio/mpeg;base64,${b64}`);
          activeAudioRef.current = audio;
          audio.onended = () => resolve();
          audio.onpause=()=>resolve();
          audio.onerror = () => {failed=true;resolve();};
          audio.play().catch(() => {failed=true;resolve();});
        });
      }
      activeAudioRef.current = null;
      setVoiceState("idle");
      if (!failed) return;
      setVoiceError("Cloud audio could not play. Trying browser speech.");
    }
    if (typeof window !== "undefined" && "speechSynthesis" in window && fallbackText) {
      setVoiceState("speaking");
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(fallbackText.replace(/\s*\[K:\d+\]/g, ""));
      utter.lang = locale === "hi-IN" ? "hi-IN" : "en-IN";
      utter.onend = () => setVoiceState("idle");
      utter.onerror = (event) => {
        setVoiceState("idle");
        if (!["canceled","interrupted"].includes(event.error)) setVoiceError("Audio playback unavailable. Read the response above.");
      };
      window.speechSynthesis.speak(utter);
    }
  }

  async function submitTranscript() {
    if (!input.trim() || streaming || !token) return;
    setStreaming(true);
    setVoiceError("");
    try {
      const data = await apiFetch("/api/v1/voice/utterance", token, {
        method:"POST", body:JSON.stringify({transcript:input.trim(),language:locale,speak_reply:voiceRepliesEnabled,
          conversation_id:conversationId,selected_product_id:selectedProduct?.id ?? null})
      });
      setInput("");
      handleVoiceReplyPayload(data);
    } catch (error) {
      setVoiceError(error instanceof Error ? error.message : "Voice request failed");
    } finally {
      setStreaming(false);
    }
  }

  function handleVoiceReplyPayload(data: any) {
    setMessages(prev=>prev.filter(m=>m.id!=="voice-preview"));
    setConversationId(data.conversation_id);
    if (data.topic_changed) setStatusBanner("");
    if (data.searched || data.topic_changed) {setShowCollection(false);setSelectedProduct(null);setCompareIds([]);}
    if (data.products?.length === 1) setSelectedProduct(data.products[0]);
    if(data.stt_provider){
      setStatusBanner(data.asr_confidence<0.65?"Please check what I heard.":"");
      if(data.asr_confidence<0.65) setInput(data.transcript || "");
    }
    setMessages((prev) => [
      ...prev,
      {
        id: `vu-${Date.now()}`,
        role: "customer",
        channel: "voice",
        text: data.transcript || "[voice audio]",
      },
      {
        id: `va-${Date.now() + 1}`,
        turnId: data.turn_id,
        role: "assistant",
        channel: "voice",
        text: data.reply,
        topicChanged: data.topic_changed,
        storeLinks: data.store_links,
        catalogError: data.searched && (data.reply?.includes("catalog is unavailable") || data.reply?.startsWith("Search is")),
        products: data.products,
        toolsUsed:data.searched ? ["search_products"] : [],
        knowledgeIds: data.knowledge_ids_used,
        isFallback: data.is_fallback,
        latencyMs: data.latencies_ms?.total_pipeline_ms,
      },
    ]);
    if (voiceRepliesEnabled) {
      playAudioChunks(data.audio_chunks_b64 || [], data.reply);
    } else {
      setVoiceState("idle");
    }
  }

  async function toggleMicRecording() {
    setVoiceError("");
    if (recordingMic && mediaRecorderRef.current) {
      mediaRecorderRef.current.stop();
      setRecordingMic(false);
      return;
    }
    if (!token || typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      setVoiceError("Microphone access is not available in this browser.");
      return;
    }
    try {
      interruptVoice();
      const stream = await navigator.mediaDevices.getUserMedia({ audio: {echoCancellation:true, noiseSuppression:true, autoGainControl:true, channelCount:1} });
      let recorder: MediaRecorder;
      try { recorder = new MediaRecorder(stream); }
      catch (error) {stream.getTracks().forEach(t=>t.stop()); throw error;}
      audioChunksRef.current = [];
      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) audioChunksRef.current.push(ev.data);
      };
      const stopTimer = window.setTimeout(() => {
        if (recorder.state === "recording") recorder.stop();
      }, 25000);
      recorder.onstop = async () => {
        setStreaming(true);
        window.clearTimeout(stopTimer);
        setRecordingMic(false);
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(audioChunksRef.current, { type: recorder.mimeType || "audio/webm" });
        setVoiceState("thinking");
        try {
          const buf = await blob.arrayBuffer();
          const ctx = new OfflineAudioContext(1, 1, 16000);
          const decoded = await ctx.decodeAudioData(buf);
          if (!decoded.length || decoded.duration > 30) throw new Error("Please record up to 25 seconds.");
          const pcm = decoded.getChannelData(0);
          const bytes = new Uint8Array(44 + pcm.length * 2);
          const view = new DataView(bytes.buffer);
          const tag = (offset:number, value:string) => bytes.set(new TextEncoder().encode(value),offset);
          tag(0,"RIFF"); view.setUint32(4,bytes.length-8,true); tag(8,"WAVEfmt ");
          view.setUint32(16,16,true); view.setUint16(20,1,true); view.setUint16(22,1,true);
          view.setUint32(24,16000,true); view.setUint32(28,32000,true);
          view.setUint16(32,2,true); view.setUint16(34,16,true);
          tag(36,"data"); view.setUint32(40,bytes.length-44,true);
          pcm.forEach((n,i)=>view.setInt16(44+2*i,Math.round(Math.min(1,Math.max(-1,n))*32767),true));
          let binary = "";
          for (let i = 0; i < bytes.byteLength; i += 1) {
            binary += String.fromCharCode(bytes[i]);
          }
          const audioB64 = btoa(binary);
          setStatusBanner("Recognizing speech…");
          const response=await fetch(API_URL+"/api/v1/voice/utterance",{
            method:"POST",credentials:"include",headers:{"Content-Type":"application/json"},
            body:JSON.stringify({conversation_id:conversationId,audio_b64:audioB64,speak_reply:voiceRepliesEnabled,language:locale,selected_product_id:selectedProduct?.id??null,stream_progress:true})
          });
          if(!response.ok || !response.body) throw new Error("Voice request failed ("+response.status+")");
          const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
          let buffer="", completed=false;
          while(true){
            const {done,value}=await reader.read();
            if(done) break;
            const lines=(buffer+value).split("\n");
            buffer=lines.pop()||"";
            for(const line of lines){
              if(!line.trim()) continue;
              const event=JSON.parse(line);
              if(event.type==="transcript") setStatusBanner((event.confidence<0.65?"Uncertain · ":"Heard · ")+(event.text||"No clear speech"));
              if(event.type==="progress") setStatusBanner(event.message);
              if(event.type==="products" && event.products?.length) {
                setShowCollection(false);
                setMessages(prev=>[...prev.filter(m=>m.id!=="voice-preview"),{id:"voice-preview",role:"assistant",channel:"voice",text:"Matching listings",products:event.products}]);
              }
              if(event.type==="answer") setStatusBanner(event.text);
              if(event.type==="done"){completed=true;handleVoiceReplyPayload(event.data);}
            }
          }
          if(!completed)throw new Error("Voice processing interrupted. Please try again.");
        } catch (err: any) {
          setMessages(prev=>prev.filter(m=>m.id!=="voice-preview"));
          setStatusBanner("");setVoiceError(err.message || "Voice transcription failed.");
          setVoiceState("idle");
        } finally {setStreaming(false);}
      };
      mediaRecorderRef.current = recorder;
      try {recorder.start();} catch(error) {
        window.clearTimeout(stopTimer);
        stream.getTracks().forEach(t=>t.stop());
        throw error;
      }
      setRecordingMic(true);
      setVoiceState("listening");
    } catch (err: any) {
      setVoiceError(err.message || "Microphone permission denied.");
      setVoiceState("idle");
    }
  }

  function interruptVoice() {
    if (activeAudioRef.current) {
      activeAudioRef.current.pause();
      activeAudioRef.current = null;
    }
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    if (recordingMic && mediaRecorderRef.current) {
      discardRecording();
      setRecordingMic(false);
    }
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "interrupt" }));
    }
    setVoiceState("idle");
  }

  function toggleCompare(pid: number) {
    setCompareIds((prev) =>
      prev.includes(pid) ? prev.filter((id) => id !== pid) : [...prev.slice(-3), pid]
    );
  }

  const sellerLink=(p:ProductItem)=>p.web_source ? /^https:\/\/[a-z0-9.-]+\//i.test(p.purchase_url) : access?.stores?.some(host=>p.purchase_url.startsWith("https://"+host+"/products/"));
  const activeMessages=messages.slice(messages.map(m=>!!m.topicChanged).lastIndexOf(true)+1).reverse();
  const resultMessage=activeMessages.find(m=>m.products?.length || m.toolsUsed?.includes("search_products"));
  const stores=activeMessages.find(m=>m.storeLinks && Object.keys(m.storeLinks).length)?.storeLinks;
  const matches=resultMessage?.products;
  const [showCollection,setShowCollection]=useState(false);
  const failedSearch=resultMessage?.catalogError && !showCollection;
  const visibleItems=matches && !showCollection ? matches : catalog;
  const comparedProducts = [...new Map([...catalog,...(matches||[])].map(p=>[p.id,p])).values()].filter((p) => compareIds.includes(p.id));

  if (!token || !user) {
    return (
      <main id="main-content" className="access">
        <section className="story">
          <strong><i aria-hidden="true">L</i> LoomCommerce</strong>
          <div><small>Storefront</small><h1>Find your<br/>next favourite.</h1><p>Compare styles, check stock and ask about store policies in your own words.</p></div>
          <aside><small>Example conversation</small><div>Can I exchange these if the fit is off?</div><div>I’ll check the policy for this seller.</div></aside>
        </section>
        <section className="signin">
        <div>
          <nav><strong>Storefront</strong>{access && <a href={access.staff}>Staff console ↗</a>}</nav>
          <h2>{authMode === "login" ? "Welcome back" : "Create an account"}</h2>
          {access?.demo && !access.auth0 && <p className="sample">Local demo · Sample credentials are prefilled</p>}
          {access?.sso && <a className="sso" href={API_URL+"/api/v1/auth/oidc/start?portal=shopper"}>{access.auth0 ? "Continue with Google" : "Continue with single sign-on →"}</a>}
          {access?.auth0 && <p className="mt-3 text-xs text-slate-600">Or use email and password. Use the same sign-in method each time to see your saved chats.</p>}
          <form onSubmit={handleAuth} className="mt-6 space-y-4">
            <div hidden={access?.auth0}>
              <label htmlFor="tenant" className="block text-xs font-medium uppercase text-slate-600">
                Store Code
              </label>
              <input
                id="tenant"
                value={tenantId}
                onChange={(e) => setTenantId(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                required
              />
            </div>
            <div>
              <label htmlFor="email" className="block text-xs font-medium uppercase text-slate-600">
                Email
              </label>
              <input
                id="email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                required
              />
            </div>
            <div>
              <label htmlFor="password" className="block text-xs font-medium uppercase text-slate-600">
                {authMode==="register"?"Password (at least 12 characters)":"Password"}
              </label>
              <input
                id="password"
                type="password" minLength={authMode==="register"?12:1} autoComplete={authMode==="register"?"new-password":"current-password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                required
              />
            </div>
            {authMode === "login" && <details><summary className="cursor-pointer text-xs">Use an authenticator code</summary>
              <input aria-label="Authenticator code" autoComplete="one-time-code" inputMode="numeric" value={totpCode} onChange={e=>setTotpCode(e.target.value)} />
            </details>}
            {authError && (
              <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-xs text-red-700">
                {authError}
              </p>
            )}
            <button
              type="submit" disabled={!ready || !access}
              className="w-full rounded-lg bg-teal-700 px-4 py-2.5 text-sm font-medium text-white hover:bg-teal-800"
            >
              {authMode === "login" ? "Sign in to Storefront" : "Register & Continue"}
            </button>
          </form>


          <div className="mt-4 flex items-center justify-between text-xs text-slate-500">
            <button
              type="button"
              onClick={() => { setEmail(""); setPassword(""); setAuthError(""); setAuthMode(authMode === "login" ? "register" : "login"); }}
              className="font-medium text-teal-700 hover:underline"
            >
              {authMode === "login" ? "Create a shopper account" : "Already have an account? Sign in"}
            </button>
          </div>
        </div></section>
      </main>
    );
  }

  return (
    <div className="flex min-h-screen flex-col">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex items-center gap-3">
            <Sparkles className="h-5 w-5 text-teal-700" />
            <span className="text-lg font-bold text-slate-900">LoomCommerce</span>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <button type="button" disabled={cannotSwitch} onClick={startFresh} className="rounded-lg bg-teal-800 px-3 py-2 text-sm font-medium text-white disabled:opacity-50">New chat</button>
            <button type="button" disabled={cannotSwitch} onClick={()=>browseChats()} className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-medium text-teal-800 disabled:opacity-50">Chat history</button>
            <label className="flex items-center gap-1.5 text-xs text-slate-600">
              <Globe className="h-4 w-4" />
              <span className="sr-only">Language</span>
              <select
                aria-label="Language"
                value={locale}
                onChange={(e) => setLocale(e.target.value as any)}
                className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs"
              >
                <option value="en-IN">English (India)</option>
                <option value="hinglish">Hinglish</option>
                <option value="hi-IN">हिन्दी (Hindi)</option>
              </select>
            </label>

            <button
              type="button"
              onClick={eraseHistory}
              className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2.5 py-1 text-xs text-slate-600 hover:bg-slate-50"
              title="Erase my conversation history (DPDPA)"
            >
              <Trash2 className="h-3.5 w-3.5" /> Erase Data
            </button>

            <span className="text-xs text-slate-600">{user.email.endsWith("@sso.invalid") ? "Shopper" : user.email}</span>
            <button
              type="button"
              onClick={logout}
              className="rounded-md bg-slate-100 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-200"
            >
              Sign out
            </button>
          </div>
        </div>
      </header>

      <dialog ref={historyDialog} aria-labelledby="saved-title" className="m-auto w-[min(92vw,32rem)] rounded-2xl bg-white p-5 shadow-2xl backdrop:bg-slate-950/40">
        <div className="flex items-center justify-between">
          <h2 id="saved-title" className="text-lg font-semibold">Your conversations</h2>
          <button type="button" className="rounded-lg bg-slate-100 px-3 py-2 text-sm" onClick={()=>historyDialog.current?.close()}>Close</button>
        </div>
        <p className="my-3 text-sm text-slate-600">Resume a conversation with its own shopping preferences and budget.</p>
        {historyError && <p role="alert" className="text-sm text-red-700">{historyError}</p>}
        <div className="max-h-[56vh] space-y-2 overflow-auto">
          {savedChats.map(c=><button type="button" disabled={historyBusy} key={c.id} onClick={()=>openChat(c.id)} className="block w-full rounded-xl border border-slate-200 p-3 text-left hover:border-teal-600 hover:bg-teal-50">
            <strong className="block break-words text-sm">{c.summary}</strong>
            <span className="text-xs text-slate-500">{c.id===conversationId?"Current · ":""}{new Date(c.updated_at).toLocaleString()} · {c.messages} messages</span>
          </button>)}
          {historyBusy ? <p role="status">Loading conversations…</p> : !savedChats.length && !historyError && <p>No saved conversations yet.</p>}
          {nextPage && <button type="button" disabled={historyBusy} onClick={()=>browseChats(nextPage)} className="p-2 text-sm text-teal-800">Show older chats</button>}
        </div>
      </dialog>
      <main id="main-content" className="mx-auto grid w-full max-w-7xl flex-1 grid-cols-1 gap-6 px-4 py-6 lg:grid-cols-12">
        <div className="overview lg:col-span-12"><div><small>Personal shopping</small><h2>{selectedProduct ? selectedProduct.name : "What’s on your list?"}</h2></div><p>Search by style, budget or size.<br/>Select an item for seller-specific answers.</p></div>
        <section className="flex flex-col rounded-2xl border border-slate-200 bg-white shadow-sm lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-5 py-3.5">
            <div>
              <h1 className="flex items-center gap-2 text-base font-semibold text-slate-900">
                <MessageSquare className="h-4 w-4 text-teal-700" /> Shopping Concierge
              </h1>
              <p className="text-xs text-slate-500">
                {selectedProduct
                  ? `Selected: ${selectedProduct.name} (${selectedProduct.seller} · ${selectedProduct.category})`
                  : access?.webSearch ? "Search stores, compare prices or ask for buying advice." : "Search across stores, compare products or ask for buying advice."}
              </p>
            </div>
            <div className="flex items-center gap-2">
              {voiceState !== "idle" && (
                <button
                  type="button"
                  onClick={interruptVoice}
                  className="inline-flex items-center gap-1 rounded-full border border-red-300 bg-red-50 px-3 py-1.5 text-xs font-medium text-red-700 hover:bg-red-100"
                >
                  <Square className="h-3 w-3 fill-current" /> Stop ({voiceState})
                </button>
              )}
              <button
                type="button"
                onClick={() => setVoiceRepliesEnabled((v) => !v)}
                className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium ${
                  voiceRepliesEnabled
                    ? "bg-teal-700 text-white hover:bg-teal-800"
                    : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                }`}
              >
                {voiceRepliesEnabled ? <Volume2 className="h-3.5 w-3.5" /> : <VolumeX className="h-3.5 w-3.5" />}
                {voiceRepliesEnabled ? "Voice Replies: On" : "Voice Replies: Off"}
              </button>
            </div>
          </div>

          {voiceError && (
            <div className="border-b border-red-100 bg-red-50 px-5 py-2 text-xs text-red-700">
              {voiceError}
            </div>
          )}

          {statusBanner && (
            <div role="status" className="mx-5 mt-3 flex items-center gap-2 rounded-lg bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
              <CheckCircle2 className="h-4 w-4 shrink-0" /> {statusBanner}
            </div>
          )}

          <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4" style={{ maxHeight: "560px" }}>
            {messages.length === 0 && (
              <div className="rounded-xl border border-dashed border-slate-200 p-5 text-sm text-slate-600">
                <p className="font-medium text-slate-800">What are you looking for?</p>
                <div className="mt-3 flex flex-wrap gap-2">
                  {[
                    "Show white sneakers under ₹3,000", "Bags under ₹2,500", "Books under ₹500", "How do I compare two products?",
                    "If the size doesn't fit, can I exchange it, and who pays for pickup?",
                    "Shoe chota nikla toh badal sakte hain? Extra paisa lagega?",
                    "Place the order for me right now",
                  ].map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => sendChat(prompt)}
                      className="rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs text-slate-700 hover:border-teal-400 hover:bg-teal-50"
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((msg) => (
              <div
                key={msg.id}
                className={`flex flex-col ${msg.role === "customer" ? "items-end" : "items-start"}`}
              >
                <div
                  className={`max-w-[88%] rounded-2xl px-4 py-3 text-sm ${
                    msg.role === "customer"
                      ? "bg-teal-700 text-white"
                      : "border border-slate-200 bg-slate-50 text-slate-900"
                  }`}
                >
                  <div className="mb-1 flex items-center gap-2 text-[10px] uppercase tracking-wider opacity-75">
                    <span>{msg.role === "customer" ? "You" : "Loom"}</span>
                    <span>·</span>
                    <span>{msg.channel}</span>
                    {msg.knowledgeIds && msg.knowledgeIds.length > 0 && (
                      <span>· Reviewed answer</span>
                    )}
                  </div>
                  {msg.text && <FormattedMessage text={msg.text} />}
                  {msg.progress && streaming && !msg.turnId && <div role="status" className="flex items-center gap-2 text-sm text-teal-800"><Loader2 className="h-4 w-4 animate-spin"/>{msg.progress}</div>}

                  {msg.products && msg.products.length > 0 && (
                    <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {msg.products.map((p) => (
                        <div key={p.id} className="rounded-xl border border-slate-200 bg-white p-3 text-xs text-slate-800">
                          <ProductArt item={p} />
                          <div className="font-semibold text-slate-900">{p.name}</div>
                          {p.web_source && p.brand && <p className="text-xs text-slate-600">Brand · {p.brand}</p>}
                          {p.web_source && p.colour && <p className="text-xs text-teal-800">{p.colour}</p>}
                          <div className="mt-0.5 text-slate-500">
                            {p.seller} · {p.category}
                          </div>
                          <div className="mt-1 flex items-center justify-between font-semibold text-teal-800">
                            <span>{p.price_inr > 0 ? `₹${p.price_inr.toLocaleString()}` : "See live price on site"}</span>
                            <span>{p.web_source ? "Check price & stock" : p.cached ? "Saved price · Check stock" : p.stock===null ? "Available" : p.stock+" in stock"}</span>
                          </div>
                          <div className="mt-2 flex flex-wrap gap-1.5">
                            <button
                              type="button"
                              onClick={() => {setSelectedProduct(p);setStatusBanner("Selected · "+p.name);}}
                              className="rounded bg-teal-50 px-2 py-1 text-[11px] font-medium text-teal-800 hover:bg-teal-100"
                            >
                              {selectedProduct?.id===p.id ? "Selected" : "Select"}
                            </button>
                            {p.image_url?.startsWith("data:") ? <button type="button" className="rounded bg-slate-100 px-2 py-1 text-[11px]" onClick={()=>{ setSelectedProduct(p); setStatusBanner(p.name+" · "+p.description+(p.sizes_uk?.length ? " · UK "+p.sizes_uk.join(", ") : "")); }}>Details</button> :
                            sellerLink(p) && <a
                              href={p.purchase_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1 rounded bg-slate-900 px-2 py-1 text-[11px] font-medium text-white hover:bg-slate-700"
                            >
                              {p.web_source?"Open source":"View at seller"} <ExternalLink className="h-3 w-3" />
                            </a>}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}

                  {msg.isFallback && (
                    <div className="mt-3 flex flex-wrap gap-2 border-t border-slate-200 pt-2">
                      <button
                        type="button"
                        onClick={() => setInput("Show white sneakers under ₹3,000")}
                        className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                      >
                        Continue shopping
                      </button>
                      <button
                        type="button"
                        onClick={() => requestHandoff(false,msg.turnId)}
                        className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                      >
                        <Headphones className="h-3 w-3" /> Hand off to human
                      </button>
                      <button
                        type="button"
                        onClick={() => requestHandoff(true,msg.turnId)}
                        className="rounded-md bg-teal-700 px-2.5 py-1 text-xs font-medium text-white hover:bg-teal-800"
                      >
                        Notify me when answered
                      </button>
                    </div>
                  )}
                </div>

                {msg.role === "assistant" && msg.turnId && (
                  <div className="mt-1 flex items-center gap-2 px-1">
                    <button
                      type="button"
                      aria-label="Helpful reply"
                      onClick={() => sendFeedback(msg, "up")}
                      className={`rounded p-1 text-xs ${
                        msg.feedback === "up"
                          ? "bg-emerald-100 text-emerald-800"
                          : "text-slate-400 hover:text-slate-700"
                      }`}
                    >
                      <ThumbsUp className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      aria-label="Unhelpful reply"
                      onClick={() => sendFeedback(msg, "down")}
                      className={`rounded p-1 text-xs ${
                        msg.feedback === "down"
                          ? "bg-red-100 text-red-800"
                          : "text-slate-400 hover:text-slate-700"
                      }`}
                    >
                      <ThumbsDown className="h-3.5 w-3.5" />
                    </button>
                  </div>
                )}
              </div>
            ))}
            <div ref={chatEndRef} />
          </div>

          {access?.microphone && <p role="status" className="mx-4 my-1 text-xs text-slate-600">{recordingMic ? "Listening · Press Stop to send" : access.localEnglish ? "English voice input · Local recognition" : "Voice messages use cloud processing"} · 25 seconds maximum</p>}
          {access?.demo && !access.webSearch && <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-xs text-slate-600">
            <span>{access.microphone ? "Or test a typed transcript" : "Voice test · Type a transcript below"}</span>
            <button type="button" disabled={!input.trim() || streaming} className="font-semibold text-teal-800 disabled:opacity-50" onClick={submitTranscript}>Run voice transcript</button>
          </div>}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              sendChat();
            }}
            className="flex items-center gap-2 border-t border-slate-100 p-4"
          >
            <input
              type="text"
              aria-label="Ask a shopping or policy question"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Try “Books under ₹500” or “How do I choose a laptop?”"
              className="min-w-0 flex-1 rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm"
            />
            <button
              type="button"
              disabled={streaming || voiceState==="thinking" || (access?.localEnglish && locale==="hi-IN")} hidden={!access?.microphone} style={{display:access?.microphone ? undefined : "none"}}
              onClick={toggleMicRecording}
              aria-label={recordingMic ? "Stop voice recording" : "Speak via microphone"}
              title={access?.localEnglish ? "English audio is transcribed locally on this server. The transcript is saved with your chat." : "Audio may be processed by a cloud speech service. The transcript is saved with your chat."}
              className={`inline-flex items-center gap-1.5 rounded-xl px-3 py-2.5 text-sm font-medium ${
                recordingMic
                  ? "animate-pulse bg-red-600 text-white hover:bg-red-700"
                  : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              {recordingMic ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
              {recordingMic ? "Stop" : "Speak"}
            </button>
            <button
              type="submit"
              disabled={streaming || recordingMic || voiceState==="thinking"}
              className="inline-flex items-center gap-1.5 rounded-xl bg-teal-700 px-4 py-2.5 text-sm font-medium text-white hover:bg-teal-800 disabled:opacity-50"
            >
              {streaming ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
              Send
            </button>
          </form>
        </section>

        {/* Right: Live Store Catalog + Compare */}
        <aside className="space-y-4 lg:col-span-5">
          {comparedProducts.length >= 2 && (
            <div className="rounded-2xl border border-teal-200 bg-teal-50/50 p-4">
              <div className="flex items-center justify-between">
                <h2 className="flex items-center gap-1.5 text-sm font-semibold text-teal-900">
                  <Scale className="h-4 w-4" /> Compare ({comparedProducts.length})
                </h2>
                <button
                  type="button"
                  onClick={() => setCompareIds([])}
                  className="text-xs text-teal-700 hover:underline"
                >
                  Clear
                </button>
              </div>
              <div className="mt-2 grid grid-cols-2 gap-2 text-xs">
                {comparedProducts.map((cp) => (
                  <div key={cp.id} className="rounded-lg bg-white p-2.5 shadow-xs">
                    <div className="font-semibold">{cp.name}</div>
                    <div className="text-slate-500">{cp.seller}</div>
                    <div className="mt-1 font-bold text-teal-800">₹{cp.price_inr.toLocaleString()}</div>
                    <div>{cp.web_source ? "Check price & stock" : cp.cached ? "Saved price · Check stock" : cp.stock===null ? "Available" : "Stock: "+cp.stock}</div>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900">
                {failedSearch ? "Search unavailable" : (matches && !showCollection ? "Search results" : access?.webSearch ? "Your picks" : "Store collection")+(access?.webSearch && !matches ? "" : " ("+visibleItems.length+")")}
              </h2>
              {matches && !access?.webSearch && <button type="button" className="text-xs text-teal-700" onClick={()=>setShowCollection(!showCollection)}>{showCollection ? "Show matches":"Browse store"}</button>}
            </div>
            {stores && <div className="mb-4 border-b border-slate-100 pb-3">
              <p className="mb-2 text-xs text-slate-500">Search directly at a store · Prices and filters may vary</p>
              <div className="flex flex-wrap gap-2">{Object.entries(stores).map(([domain,url])=>/^https:\/\/www\.(amazon\.in|flipkart\.com|myntra\.com)\//.test(url) && <a key={domain} href={url} rel="noopener noreferrer" target="_blank" className="inline-flex items-center gap-1 rounded-full bg-teal-50 px-3 py-1 text-xs font-medium capitalize text-teal-900 hover:bg-teal-100">{domain.split(".")[0]} <ExternalLink size={12}/></a>)}</div>
            </div>}
            <div className="grid max-h-[600px] grid-cols-1 gap-3 overflow-y-auto pr-1 sm:grid-cols-2">
              {!visibleItems.length && <p role="status" className="col-span-full rounded-xl bg-slate-50 p-4 text-sm">{failedSearch ? "Search could not complete. See the message in chat." : matches && !showCollection ? "No matching items with a verified price. Try a different search." : access?.webSearch ? "Ask for an item in chat to search the web. Listings with a price and source will appear here." : catalogNote}</p>}
              {visibleItems.map((p) => {
                const isSel = selectedProduct?.id === p.id;
                const isCmp = compareIds.includes(p.id);
                return (
                  <div
                    key={p.id}
                    className={`rounded-xl border p-3 transition ${
                      isSel ? "border-teal-600 bg-teal-50/40" : "border-slate-200 bg-white"
                    }`}
                  >
                    <ProductArt item={p}/>
                    <div className="text-[11px] font-medium uppercase text-slate-500">
                      {p.seller} · {p.category}
                    </div>
                    <div className="mt-0.5 text-sm font-semibold text-slate-900">{p.name}</div>
                    {sellerLink(p) && <>
                      <p className="my-1 text-xs text-slate-600">{[p.colour,p.variant,(p.apparel_sizes?.length ? "Sizes "+p.apparel_sizes.join(", ") : p.sizes_uk?.length ? "UK "+p.sizes_uk.join(", ") : "")].filter(Boolean).join(" · ")}</p>
                      <details className="mb-1 text-xs text-slate-600"><summary className="cursor-pointer text-teal-800">Seller details</summary><p className="py-2">{p.description}</p></details>
                      <a href={p.purchase_url} target="_blank" rel="noopener noreferrer" className="text-xs font-medium text-teal-800 underline">View at {p.seller} ↗</a>
                    </>}
                    <div className="mt-1 flex items-center justify-between text-xs">
                      <span className="font-bold text-teal-800">₹{p.price_inr.toLocaleString()}</span>
                      <span className="text-slate-500">{p.web_source ? "Check price & stock" : p.cached ? "Saved price · Check stock" : p.stock===null ? "Available" : p.stock+" left"}</span>
                    </div>
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      <button
                        type="button"
                        onClick={() => {setSelectedProduct(p);setStatusBanner("Selected · "+p.name);}}
                        className={`rounded px-2 py-1 text-[11px] font-medium ${
                          isSel
                            ? "bg-teal-700 text-white"
                            : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                        }`}
                      >
                        {isSel ? "Selected" : "Ask about this"}
                      </button>
                      <button
                        type="button"
                        onClick={() => toggleCompare(p.id)}
                        className={`rounded px-2 py-1 text-[11px] font-medium ${
                          isCmp ? "bg-amber-100 text-amber-900" : "bg-slate-100 text-slate-700"
                        }`}
                      >
                        {isCmp ? "Comparing" : "Compare"}
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="flex items-start gap-2 rounded-xl border border-slate-200 bg-white p-3 text-xs text-slate-600">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-teal-700" />
            <div>
              {access?.samples ? "Sample store · Product illustrations and prices are for demonstration. No orders or payments are processed." : <>Check final prices and availability with the seller. <details className="mt-2"><summary className="cursor-pointer font-medium text-teal-800">How your search works</summary>Product keywords, budget and buying questions may be processed by external services. Voice transcripts are saved with your chat.</details></>}
            </div>
          </div>
        </aside>
      </main>
    </div>
  );
}
