"use client";
import { QRCodeSVG } from "qrcode.react";
import { Portal } from "../../../shared/Portal";

import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Archive,
  BarChart3,
  BookOpen,
  CheckCircle2,
  ClipboardList,
  Eye,
  FileSearch,
  KeyRound,
  Layers,
  Mic,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Wrench,
  XCircle,
} from "lucide-react";
import { API_URL, AdminUser, adminFetch } from "@/lib/api";

const replyOnly = (c:any) => ["OUT_OF_SCOPE","AMBIGUOUS","TRANSIENT","SEARCH_MISS"].includes(c?.cause_class);

type TabId =
  | "inbox"
  | "needs_answer"
  | "tool_requests"
  | "audio_issues"
  | "knowledge"
  | "releases"
  | "analytics"
  | "audit";

export default function AdminConsolePage() {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<AdminUser | null>(null);
  const [tenantId, setTenantId] = useState("demo-store");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [pendingGoogle,setPendingGoogle]=useState(false);
  const [enrollEmail,setEnrollEmail]=useState("");
  const [newPassword,setNewPassword]=useState("");
  const [confirmPassword,setConfirmPassword]=useState("");
  const [totpCode, setTotpCode] = useState("");
  const [authError, setAuthError] = useState("");

  const [tab, setTab] = useState<TabId>("needs_answer");
  const [banner, setBanner] = useState("");

  // Data state
  const [clusters, setClusters] = useState<any[]>([]);
  const [toolRequests, setToolRequests] = useState<any[]>([]);
  const [audioData, setAudioData] = useState<{ audio_clusters: any[]; low_confidence_turns: any[] }>({
    audio_clusters: [],
    low_confidence_turns: [],
  });
  const [kbData, setKbData] = useState<any>({
    knowledge_entries: [],
    behavior_rules: [],
    examples: [],
    promotion_candidates: [],
  });
  const [evalData, setEvalData] = useState<{ eval_cases_count: number; runs: any[] }>({
    eval_cases_count: 0,
    runs: [],
  });
  const [analytics, setAnalytics] = useState<any>(null);
  const [auditLogs, setAuditLogs] = useState<any[]>([]);

  // Resolve + Preview workflow state
  const [selectedCluster, setSelectedCluster] = useState<any>(null);
  const [clusterEvents, setClusterEvents] = useState<any[]>([]);
  const [researchUrl, setResearchUrl] = useState("");
  const [answerText, setAnswerText] = useState("");
  const [calculateReturn,setCalculateReturn]=useState(false);
  const [lessonType, setLessonType] = useState("policy");
  const [scopeLevel, setScopeLevel] = useState("seller_category");
  const [riskLevel, setRiskLevel] = useState("normal");
  const [validUntil, setValidUntil] = useState("2027-12-31");
  const [sourceRefs, setSourceRefs] = useState("ops-policy-sheet");
  const [restrictions,setRestrictions]=useState<any[]>([]);
  const [searchSubject,setSearchSubject]=useState("");
  const draftId=React.useRef<number|null>(null);
  const [useStrategy,setUseStrategy]=useState(false);
  const [drafting,setDrafting]=useState(false);
  const [fields,setFields]=useState<Record<string,string>>({});
  const splitList=(key:string)=>(fields[key]||"").split(",").map(s=>s.trim()).filter(Boolean);

  const [extraAliases, setExtraAliases] = useState("");
  const [previewResult, setPreviewResult] = useState<any>(null);
  const [replaceAck, setReplaceAck] = useState(false);
  const [shadowDiffs, setShadowDiffs] = useState<any[] | null>(null);

  // TOTP Setup modal state
  const [totpSetup, setTotpSetup] = useState<{ secret: string; otpauth_url: string } | null>(null);
  const [totpVerifyInput, setTotpVerifyInput] = useState("");

  const [syncNote,setSyncNote]=useState("Connecting");
  const liveVersion=React.useRef(0);
  const loadAll = useCallback(async (tok: string) => {
    const version=++liveVersion.current;
    try {
      const {questions:c,restrictions:r,tools:t,audio:a,knowledge:k,evaluations:e,stats:an,history:au} =
        await adminFetch<any>("/api/admin/v1/dashboard?full=true",tok,{cache:"no-store"});
      if(version!==liveVersion.current)return;
      setSyncNote("Updated "+new Date().toLocaleTimeString());
      setRestrictions(r.clusters);
      setClusters(c.clusters);
      setToolRequests(t.tool_requests);
      setAudioData(a);
      setKbData(k);
      setEvalData(e);
      setAnalytics(an);
      setAuditLogs(au.audit);
    } catch (err: any) {
      setBanner(`Refresh note: ${err.message}`);
    }
  }, []);

  const [access, setAccess] = useState<{demo:boolean; auth0?:boolean; sso:boolean; shopper:string; staff:string} | null>(null);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    let live = true;
    localStorage.removeItem("loom_admin_token");
    const reason = new URLSearchParams(location.search).get("auth");
    if (reason==="verify") setPendingGoogle(true);
    else if (reason) setAuthError(reason === "mfa" ? "Use your password and authenticator code." : "Single sign-on failed. Check your account or use your password.");
    async function restore() {
      try {
        const config = await adminFetch<NonNullable<typeof access>>("/api/v1/auth/options", null);
        if (!live) return;
        setAccess(config);

        if (config.demo && !config.auth0) {
          setEmail("admin@loom.demo");
          setPassword("admin-demo-pass-2026");
        }
        const account = await adminFetch<AdminUser>("/api/v1/auth/me", null).catch(() => null);
        if (live && account) {
          setToken("session");
          setUser(account);
          await loadAll("session");
        }
      } catch {
        if (live) setAuthError("Store API unavailable. Check your connection and refresh.");
      } finally {
        if (live) setReady(true);
      }
    }
    void restore();
    return () => { live = false; };
  }, [loadAll]);

  useEffect(()=>{
    if(!token)return;
    let running=false, disposed=false, pending=false;
    const controller=new AbortController();
    const update=async()=>{
      if(disposed)return;
      if(running){pending=true;return;}
      running=true;
      const version=liveVersion.current;
      try {
        const {stats,questions,tools,audio,restrictions:rules}=await adminFetch<any>("/api/admin/v1/dashboard",token,{cache:"no-store"});
        if(disposed||version!==liveVersion.current)return;
        setAnalytics(stats);
        setRestrictions(rules.clusters);
        setClusters(questions.clusters);
        setToolRequests(tools.tool_requests);
        setAudioData(audio);
        setSyncNote("Updated "+new Date().toLocaleTimeString());
      } catch {
        if(!disposed && version===liveVersion.current)setSyncNote("Update failed · retrying");
      } finally {
        running=false;
        if(pending && !disposed){pending=false;void update();}
      }
    };
    const listen=async()=>{
      let revision="";
      while(!disposed){
        try {
          const res=await adminFetch<{revision:string}>("/api/admin/v1/review-changes?since="+encodeURIComponent(revision),token,{cache:"no-store",signal:controller.signal});
          if(disposed)return;
          if(revision!==res.revision)void update();
          revision=res.revision;
        } catch {
          if(disposed)return;
          await new Promise(resolve=>window.setTimeout(resolve,3000));
        }
      }
    };
    void listen();
    const timer=window.setInterval(()=>{if(!document.hidden)void update();},5000);
    document.addEventListener("visibilitychange",update);
    window.addEventListener("focus",update);
    return ()=>{disposed=true;controller.abort();window.clearInterval(timer);document.removeEventListener("visibilitychange",update);window.removeEventListener("focus",update);};
  },[token]);

  async function handleLogin(e: React.FormEvent) {
    e.preventDefault();
    if(signingIn) return;
    setSigningIn(true);
    setAuthError("");
    try {
      const res = await adminFetch<{ destination: string; user: AdminUser }>(pendingGoogle?"/api/v1/auth/staff/verify":"/api/v1/auth/login", null, {
        method: "POST",
        body: JSON.stringify(pendingGoogle?{code:totpCode}:{
          tenant_id: tenantId,
          email,
          password,
          totp_code: totpCode || null,
        }),
      });
      if (res.destination !== location.origin) {
        location.replace(res.destination);
        return;
      }
      history.replaceState(null,"",location.pathname);
      setPendingGoogle(false);
      setPassword("");
      setTotpCode("");
      setToken("session");
      setUser(res.user);
      await loadAll("session");
    } catch (err: any) {
      setAuthError(err.message || "Login failed");
    } finally { setSigningIn(false); }
  }

  async function logout() {
    try {
      await adminFetch("/api/v1/auth/logout", token, {method: "POST"});
      location.replace(location.origin);
    } catch {
      window.alert("Sign out failed. Check your connection and retry.");
    }
  }

  async function openCluster(clusterId: number) {
    if (!token) return;
    const res = await adminFetch<{ cluster: any; example_events: any[] }>(
      `/api/admin/v1/clusters/${clusterId}`,
      token
    );
    setScopeLevel(res.cluster.product_id && res.example_events.some(e=>e.signal_type==="missing_specification") ? "product" : replyOnly(res.cluster) || (!res.cluster.seller && !res.cluster.category) ? "global" : res.cluster.seller && res.cluster.category ? "seller_category" : res.cluster.seller ? "seller" : "category");
    setRiskLevel("normal");
    setValidUntil("");
    setSourceRefs("");
    setExtraAliases("");
    setCalculateReturn(false);
    setLessonType("policy");
    setSearchSubject("");setUseStrategy(false);setFields({});draftId.current=res.cluster.id;
    setSelectedCluster(res.cluster);
    setClusterEvents(res.example_events);
    setPreviewResult(null);
    setShadowDiffs(null);
    setReplaceAck(false);
    setAnswerText("");
  }

  async function runResearch() {
    if (!token || !selectedCluster || !researchUrl.trim()) return;
    const res = await adminFetch<any>(`/api/admin/v1/clusters/${selectedCluster.id}/research`, token, {
      method: "POST",
      body: JSON.stringify({ seller_policy_url: researchUrl.trim() }),
    });
    setSelectedCluster((prev: any) => ({ ...prev, ai_draft: res.ai_draft, ai_sources: res.ai_sources }));
    setBanner("Fetched seller reference (marked untrusted data) and updated AI draft.");
  }

  async function submitResolveAndPreview(e: React.FormEvent) {
    e.preventDefault();
    if (!token || !selectedCluster) return;
    if(checking) return;
    setChecking(true);
    try {
      const res = await adminFetch<any>(`/api/admin/v1/clusters/${selectedCluster.id}/resolve`, token, {
        method: "POST",
        body: JSON.stringify({
          answer_text: answerText,
          search_subject: searchSubject,
          search_rule: useStrategy?{...fields,products:splitList("products"),values:splitList("values"),evidence_units:splitList("evidence_units"),evidence_terms:splitList("evidence_terms"),evidence_minimum:fields.evidence_minimum?Number(fields.evidence_minimum):null,minimum:fields.minimum?Number(fields.minimum):null,maximum:fields.maximum?Number(fields.maximum):null}:null,
          calculate_return_window:calculateReturn && lessonType==="policy" && scopeLevel==="seller_category",
          lesson_type: lessonType,
          scope_level: scopeLevel,
          seller: selectedCluster.seller || "",
          category: selectedCluster.category || "",
          product_id: selectedCluster.product_id || null,
          risk_level: riskLevel,
          valid_until: validUntil || null,
          source_refs: sourceRefs
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
          extra_aliases: extraAliases
            .split("\n")
            .map((s) => s.trim())
            .filter(Boolean),
        }),
      });
      if (res.knowledge_entry_id) {
        const preview = await adminFetch<any>(
          `/api/admin/v1/knowledge/${res.knowledge_entry_id}/preview`,
          token,
          { method: "POST" }
        );
        setPreviewResult({ ...preview, structured_lesson: res.structured_lesson });
        setBanner(`Draft #${res.knowledge_entry_id} created and evaluated across all 6 release gates.`);
      } else {
        setBanner(`Cluster resolved as ${res.lesson_type || res.status}.`);
        setSelectedCluster(null);
      }
      await loadAll(token);
    } catch (err: any) {
      setBanner(`Error: ${err.message}`);
    } finally { setChecking(false); }
  }

  async function runShadow() {
    if (!token || !previewResult) return;
    const res = await adminFetch<any>(`/api/admin/v1/knowledge/${previewResult.knowledge_entry_id}/shadow`, token, {
      method: "POST",
    });
    setShadowDiffs(res.shadow_diffs);
    setBanner(`Shadow replay completed across ${res.shadow_diffs.length} recent turns.`);
    await loadAll(token);
  }

  async function runCanary(entryId: number) {
    if (!token) return;
    await adminFetch(`/api/admin/v1/knowledge/${entryId}/canary`, token, {
      method: "POST",
      body: JSON.stringify({ canary_pct: 20 }),
    });
    setBanner(`Knowledge entry #${entryId} promoted to 20% canary rollout.`);
    await loadAll(token);
  }

  async function activateEntry(entryId: number, replaceId?: number | null) {
    if (!token) return;
    try {
      const res = await adminFetch<any>(`/api/admin/v1/knowledge/${entryId}/activate`, token, {
        method: "POST",
        body: JSON.stringify({ replace_entry_id: replaceId || null }),
      });
      setBanner(`Knowledge entry #${entryId} is now ACTIVE (v${res.version}).`);
      setPreviewResult(null);
      setSelectedCluster(null);
      await loadAll(token);
    } catch (err: any) {
      setBanner(`Activation check: ${err.message}`);
    }
  }

  async function approveHighRisk(entryId: number) {
    if (!token) return;
    try {
      const res = await adminFetch<any>(`/api/admin/v1/knowledge/${entryId}/approve`, token, {
        method: "POST",
        body: JSON.stringify({}),
      });
      setBanner(`Reviewer approved high-risk entry #${entryId} (v${res.version}).`);
      await loadAll(token);
    } catch (err: any) {
      setBanner(`Approval error: ${err.message}`);
    }
  }

  async function rollbackEntry(entryId: number) {
    if (!token) return;
    const res = await adminFetch<any>(`/api/admin/v1/knowledge/${entryId}/rollback`, token, {
      method: "POST",
    });
    setBanner(
      `Rolled back #${entryId}. Restored: ${res.restored_id ?? "none"}. Affected conversations: ${
        res.affected_conversation_ids.join(", ") || "none"
      }.`
    );
    await loadAll(token);
  }

  async function closeCluster(clusterId: number, reason: string) {
    if (!token) return;
    await adminFetch(`/api/admin/v1/clusters/${clusterId}/close`, token, {
      method: "POST",
      body: JSON.stringify({ reason }),
    });
    setSelectedCluster(null);
    setBanner(`Cluster #${clusterId} closed (${reason}).`);
    await loadAll(token);
  }

  const [pairBusy,setPairBusy] = useState(false);
  const [pairError,setPairError] = useState("");
  const [checking,setChecking] = useState(false);
  const [signingIn,setSigningIn] = useState(false);
  function clearPairing(){
    setTotpSetup(null);
    setPairError("");
    setTotpVerifyInput("");
    setEnrollEmail("");
    setNewPassword("");
    setConfirmPassword("");
  }

  async function setupTotp(){
    if (!token || pairBusy || totpSetup || user?.totp_enabled) return;
    setPairBusy(true);
    try {
      setTotpSetup(await adminFetch<{secret:string;otpauth_url:string}>("/api/v1/auth/totp/setup",token,{method:"POST"}));
    } catch(e:any){ setBanner(e.message); }
    finally { setPairBusy(false); }
  }

  async function confirmTotp(event:React.FormEvent){
    event.preventDefault();
    if (!token || pairBusy || !user) return;
    if (access?.auth0 && newPassword!==confirmPassword) {
      setPairError("The passwords do not match.");
      return;
    }
    setPairBusy(true);
    setPairError("");
    const body = access?.auth0 ? {email:enrollEmail.trim(),password:newPassword,code:totpVerifyInput} : {code:totpVerifyInput};
    try {
      await adminFetch(access?.auth0?"/api/v1/auth/staff/enroll":"/api/v1/auth/totp/verify",token,{method:"POST",body:JSON.stringify(body)});
      clearPairing();
      setUser({...user,totp_enabled:true});
      setBanner("MFA enabled. Wait for the next code before signing in again.");
    } catch(e:any){ setPairError(e.message); }
    finally { setPairBusy(false); }
  }

  if (!token || !user) {
    return (
      <Portal staff={true} destination={access?.shopper}>
          <h2>Team sign-in</h2>
          {access?.demo && !access.auth0 && <p className="sample">Local demo · Sample credentials are prefilled</p>}
          {access?.sso && !pendingGoogle && <a className="sso" href={API_URL+"/api/v1/auth/oidc/start?portal=staff"}>{access.auth0 ? "Continue with Google" : "Continue with single sign-on →"}</a>}
          {access?.auth0 && <p className="mt-4 text-sm text-slate-600">{pendingGoogle?"Complete Google sign-in with your authenticator code.":"First visit? Use your staff Google account above, then open Password & MFA. The form below requires your LoomCommerce password and a code from your authenticator app."}</p>}
          {(access?.demo || access?.auth0) && <form onSubmit={handleLogin} className="mt-5 space-y-3.5">
            <div hidden={access?.auth0}>
              <label htmlFor="a-tenant" className="block text-xs font-medium uppercase text-slate-600">
                Store Code
              </label>
              <input
                id="a-tenant"
                value={tenantId}
                onChange={(e) => setTenantId(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                required
              />
            </div>
            {!pendingGoogle && <>
            <div>
              <label htmlFor="a-email" className="block text-xs font-medium uppercase text-slate-600">
                Staff Email
              </label>
              <input
                id="a-email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                required
              />
            </div>
            <div>
              <label htmlFor="a-pass" className="block text-xs font-medium uppercase text-slate-600">
                Password
              </label>
              <input
                id="a-pass"
                type="password" autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                required
              />
            </div>
            </>}
            <div>
              <label htmlFor="a-totp" className="block text-xs font-medium uppercase text-slate-600">
                {access?.auth0?"Authenticator code":"TOTP Code (if enabled)"}
              </label>
              <input
                id="a-totp"
                value={totpCode}
                onChange={(e) => setTotpCode(e.target.value.replace(/\D/g,"").slice(0,6))}
                autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" required={access?.auth0} placeholder="6-digit code"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            {authError && (
              <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-xs text-red-700">
                {authError}
              </p>
            )}
            <button
              type="submit" disabled={!ready || !access || signingIn}
              className="w-full rounded-lg bg-indigo-700 px-4 py-2.5 text-sm font-medium text-white hover:bg-indigo-800"
            >
              {pendingGoogle?"Verify code":"Sign in to Admin Console"}
            </button>
          </form>}
          {pendingGoogle && <a className="text-sm text-indigo-700" href="/">Back to password sign-in</a>}
          {!access?.demo && !access?.auth0 && authError && <p role="alert">{authError}</p>}
{access?.demo && !access.auth0 && <>

          <div className="mt-4 flex flex-wrap gap-2 text-xs">
            <button
              type="button"
              onClick={() => {
                setEmail("admin@loom.demo");
                setPassword("admin-demo-pass-2026");
              }}
              className="rounded bg-slate-100 px-2 py-1 text-slate-700 hover:bg-slate-200"
            >
              Admin Demo
            </button>
            <button
              type="button"
              onClick={() => {
                setEmail("reviewer@loom.demo");
                setPassword("reviewer-demo-pass-2026");
              }}
              className="rounded bg-slate-100 px-2 py-1 text-slate-700 hover:bg-slate-200"
            >
              Reviewer Demo
            </button>
            <button
              type="button"
              onClick={() => {
                setEmail("viewer@loom.demo");
                setPassword("viewer-demo-pass-2026");
              }}
              className="rounded bg-slate-100 px-2 py-1 text-slate-700 hover:bg-slate-200"
            >
              Viewer Demo
            </button>
          </div>
</>}
      </Portal>
    );
  }

  const tabs: { id: TabId; label: string; icon: React.ReactNode; badge?: number }[] = [
    { id: "needs_answer", label: "Needs answer", icon: <Sparkles className="h-4 w-4" />, badge: clusters.length },
    { id: "inbox", label: "Support & issues", icon: <ClipboardList className="h-4 w-4" />, badge: analytics?.support?.length || 0 },
    { id: "tool_requests", label: "Tool requests", icon: <Wrench className="h-4 w-4" />, badge: toolRequests.filter(t=>t.status==="open").length },
    {
      id: "audio_issues",
      label: "Audio issues",
      icon: <Mic className="h-4 w-4" />,
      badge: audioData.audio_clusters.length,
    },
    {
      id: "knowledge",
      label: "Knowledge base",
      icon: <BookOpen className="h-4 w-4" />,
      badge: kbData.knowledge_entries.length,
    },
    { id: "releases", label: "Releases & evals", icon: <Layers className="h-4 w-4" />, badge: evalData.runs.length },
    { id: "analytics", label: "Analytics", icon: <BarChart3 className="h-4 w-4" /> },
    { id: "audit", label: "Audit log", icon: <ClipboardList className="h-4 w-4" /> },
  ];

  return (
    <div className="min-h-screen">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex items-center gap-3">
            <ShieldCheck className="h-5 w-5 text-indigo-700" />
            <span className="text-lg font-bold">Loom Governance Console</span>
            <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 text-xs font-semibold text-indigo-800">
              {user.tenant_id} · {user.role.toUpperCase()}
            </span>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              title={syncNote} onClick={() => loadAll(token)}
              className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2.5 py-1 text-xs hover:bg-slate-50"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Refresh · {syncNote}
            </button>
            {(user.role === "admin" || user.role === "reviewer") && (
              <button
                type="button"
                disabled={user.totp_enabled || pairBusy || !!totpSetup} onClick={setupTotp}
                className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2.5 py-1 text-xs hover:bg-slate-50"
              >
                <KeyRound className="h-3.5 w-3.5" /> {user.totp_enabled?"MFA enabled":access?.auth0?"Password & MFA":"MFA"}
              </button>
            )}
            <span className="text-xs text-slate-500">{user.email.endsWith("@sso.invalid") ? "Auth0 administrator" : user.email}</span>
            <button
              type="button"
              onClick={logout}
              className="rounded-md bg-slate-100 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-200"
            >
              Sign out
            </button>
          </div>
        </div>

        <nav className="mx-auto flex max-w-7xl gap-1 overflow-x-auto px-4">
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id)}
              className={`inline-flex items-center gap-1.5 border-b-2 px-3 py-2.5 text-xs font-medium whitespace-nowrap ${
                tab === t.id
                  ? "border-indigo-700 text-indigo-700"
                  : "border-transparent text-slate-600 hover:text-slate-900"
              }`}
            >
              {t.icon}
              {t.label}
              {t.badge !== undefined && (
                <span className="rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700">
                  {t.badge}
                </span>
              )}
            </button>
          ))}
        </nav>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-6">
        <section className="overview"><div><small>Learning workspace</small><h1>Review queue</h1></div>
          <div><b>{clusters.length}</b>Needs answer</div><div><b>{toolRequests.filter(t=>t.status==="open").length}</b>Tool requests</div>
          <div><b>{kbData.knowledge_entries.length}</b>Knowledge entries</div>
        </section>
        {analytics && tab==="inbox" && (
          <section className="mb-5 rounded-2xl border border-slate-200 bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="font-semibold">Support &amp; issues · {analytics.support?.length || 0} open tickets</h2>
              <button type="button" onClick={()=>setTab("needs_answer")} className="rounded-lg bg-teal-800 px-3 py-2 text-sm text-white">Review knowledge gaps</button>
            </div>
            <p className="mt-1 text-sm text-slate-600">Open Needs answer to teach a reply. Payment refusals and service failures stay here for review.</p>
            {(analytics.support || []).map((t:any)=>(
              <article key={t.id} className="mt-3 rounded-xl bg-teal-50 p-4 text-sm">
                <strong>Ticket #{t.id} · {t.kind==="human_handoff"?"Human support":"Notification request"}</strong>
                <span className="ml-3 text-xs text-slate-600">Chat #{t.conversation} · {new Date(t.at).toLocaleString()}</span>
                <p className="mt-1 break-words">{t.question}</p>
                {t.context && <p>Last question before handoff · {t.context}</p>}
              </article>
            ))}
            <h3 className="mt-4 text-sm font-semibold">Recent issues</h3>
            {(analytics.recent_signals || []).slice(0,100).map((row:any,i:number)=>(
              <div key={i} className="grid gap-1 border-t py-3 text-sm sm:grid-cols-[12rem_1fr]">
                <div><strong className="text-xs text-slate-600">{row.cause.replaceAll("_"," ")}</strong><div className="text-xs text-slate-500">{new Date(row.at).toLocaleString()}</div></div>
                <p className="break-words">{row.question}</p>
              </div>
            ))}
          </section>
        )}
        {banner && (
          <div role="status" className="mb-4 flex items-center justify-between rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-2.5 text-xs text-indigo-900">
            <span>{banner}</span>
            <button type="button" onClick={() => setBanner("")} className="font-semibold hover:underline">
              Dismiss
            </button>
          </div>
        )}

        {totpSetup && (
          <form className="pair" onSubmit={confirmTotp}>
            <div>
              <h2 className="text-lg font-semibold">Connect your authenticator</h2>
              <p>Scan this QR code in your phone’s authenticator app. Keep it private.</p>
              <QRCodeSVG data-testid="pair-code" value={totpSetup.otpauth_url} size={176} marginSize={4}/>
              <details><summary>Enter a setup key instead</summary><code>{totpSetup.secret}</code></details>
            </div>
            <div className="space-y-3">
              {access?.auth0 && <>
                <p>Finish within five minutes of Google sign-in. If time runs out, sign out and sign in again.</p>
                <label>Verified staff email<input type="email" required autoComplete="username" value={enrollEmail} onChange={e=>setEnrollEmail(e.target.value)}/></label>
                <label>New LoomCommerce password · 15+ characters<input type="password" minLength={15} required autoComplete="new-password" value={newPassword} onChange={e=>setNewPassword(e.target.value)}/></label>
                <label>Confirm password<input type="password" required minLength={15} autoComplete="new-password" value={confirmPassword} onChange={e=>setConfirmPassword(e.target.value)}/></label>
              </>}
              <label>Authenticator code<input required pattern="[0-9]{6}" autoComplete="one-time-code" inputMode="numeric" placeholder="6 digits" value={totpVerifyInput} onChange={e=>setTotpVerifyInput(e.target.value.replace(/\D/g,"").slice(0,6))}/></label>
              {pairError && <p role="alert" className="text-red-700">{pairError}</p>}
              <button disabled={pairBusy} type="submit" className="rounded-lg bg-indigo-700 px-4 py-2 text-white">Verify &amp; enable</button>
              <button type="button" className="ml-4" disabled={pairBusy} onClick={clearPairing}>Cancel setup</button>
            </div>
          </form>
        )}

        {/* TAB 1: Needs Answer */}
        {tab === "needs_answer" && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            <div className="space-y-3 lg:col-span-5">
              <h2 className="text-sm font-semibold text-slate-800">
                Questions to review
              </h2>
              <p className="text-sm text-slate-600">Review unanswered questions and unsuccessful searches. Open the conversation to check the original request. Only approved guidance goes live.</p>
              {toolRequests.some(t=>t.status==="open") && (
                <section aria-label="Open action requests" className="rounded-xl border border-indigo-200 bg-white p-4">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold">Actions the assistant couldn’t complete</h3>
                    <button type="button" className="text-xs font-semibold text-indigo-700" onClick={()=>setTab("tool_requests")}>Review all</button>
                  </div>
                  <p className="mt-1 text-xs text-slate-600">Automatically reported. An answer cannot authorize checkout or payment.</p>
                  <div className="mt-2 max-h-60 overflow-y-auto">
                    {toolRequests.filter(t=>t.status==="open").map(c=><article key={c.id} className="border-t py-2">
                      <p className="break-words text-sm font-medium">{c.latest_question || c.representative_question}</p>
                      <p className="text-xs text-slate-500">{c.count} requests · {new Date(c.last_seen).toLocaleString()}</p>
                    </article>)}
                  </div>
                </section>
              )}
              <details className="rounded-xl border bg-white p-3 text-sm">
                <summary className="cursor-pointer font-semibold">Restricted actions ({restrictions.length})</summary>
                {restrictions.map(c=><div className="border-t py-2" key={c.id}>{c.representative_question} · {c.count}× <button disabled={user.role==="viewer"} className="text-indigo-700" onClick={()=>closeCluster(c.id,"Correct refusal")}>Confirm refusal</button></div>)}
              </details>
              {clusters.length === 0 && (
                <div className="rounded-xl border border-dashed border-slate-300 bg-white p-6 text-xs text-slate-500">
                  No open knowledge gaps right now. Ask an unanswered policy question in the Customer app to populate this queue.
                </div>
              )}
              {clusters.map((c) => (
                <div
                  key={c.id}
                  className={`rounded-xl border bg-white p-4 shadow-xs transition ${
                    selectedCluster?.id === c.id ? "border-indigo-600 ring-1 ring-indigo-600" : "border-slate-200"
                  }`}
                >
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="rounded bg-amber-100 px-2 py-0.5 font-semibold text-amber-900">
                      {c.cause_class.replaceAll("_"," ")}
                    </span>
                    <span className="font-mono text-slate-500">
                      Priority {c.priority_score} · {c.count}x
                    </span>
                  </div>
                  <p className="mt-2 text-sm font-semibold text-slate-900">{c.representative_question}</p>
                  <p className="mt-1 text-xs text-slate-500">
                    {replyOnly(c) ? "Text reply only · No actions" : [c.seller || "Any seller",c.category || "Any category"].join(" · ")}
                  </p>
                  <div className="mt-3 flex gap-2">
                    <button
                      type="button"
                      onClick={() => openCluster(c.id)}
                      className="rounded-lg bg-indigo-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-800"
                    >
                      Inspect & Resolve
                    </button>
                    <button
                      type="button"
                      disabled={user.role==="viewer"} onClick={() => closeCluster(c.id, "Correct refusal")}
                      className="rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-600 hover:bg-slate-50"
                    >
                      {["TRANSIENT","SEARCH_MISS"].includes(c.cause_class)?"Mark reviewed":"Confirm Refusal"}
                    </button>
                  </div>
                </div>
              ))}
            </div>

            <div className="lg:col-span-7">
              {!selectedCluster ? (
                <div className="rounded-2xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
                  Choose a question to write and check an answer.
                </div>
              ) : (
                <div className="space-y-5 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
                  <div>
                    <div className="flex items-center justify-between">
                      <span className="rounded bg-red-50 px-2 py-0.5 text-[11px] font-semibold text-red-800">
                        {selectedCluster.unverified_claim_label}
                      </span>
                      <span className="text-xs text-slate-500">Cluster #{selectedCluster.id}</span>
                    </div>
                    <blockquote className="mt-2 rounded-lg border-l-4 border-slate-300 bg-slate-50 p-3 text-sm text-slate-800">
                      “{selectedCluster.representative_question}”
                    </blockquote>
                    {selectedCluster.product_name && <div className="mt-3 text-xs font-semibold">{selectedCluster.product_name} · {selectedCluster.seller}</div>}
                    {selectedCluster.context?.length>0 && <details className="mt-2 text-xs">
                      <summary className="cursor-pointer font-medium text-indigo-800">Recent conversation · Redacted</summary>
                      {selectedCluster.context.map((turn:any,index:number)=><p key={index} className="mt-2 break-words rounded-md bg-slate-50 p-2"><strong className="capitalize">{turn.role}</strong> · {turn.text}</p>)}
                    </details>}
                  </div>

                  {["SEARCH_MISS","TRANSIENT"].includes(selectedCluster.cause_class) ? (
                    <div className="rounded-xl bg-teal-50 p-4 text-sm">
                      <strong>Review the unsuccessful search</strong>
                      <p>Choose a hint for the same empty search or teach a strategy for related searches. Service errors cannot be published.</p>
                      {selectedCluster.cause_class==="TRANSIENT" && clusterEvents.some(e=>e.signal_type==="empty_search") && <label className="mt-3 block">Full search with original filters<input className="mt-2 block w-full rounded border p-2" value={searchSubject} onChange={e=>setSearchSubject(e.target.value)} placeholder="Enter the item, colour and budget from the conversation"/></label>}
                    </div>
                  ) : replyOnly(selectedCluster) ? (
                    <p className="text-sm text-slate-600">This reply cannot enable actions or payments.</p>
                  ) :
                  <details className="text-sm"><summary>Research a seller policy</summary>
                  <div className="rounded-xl border border-indigo-100 bg-indigo-50/50 p-4 text-xs">
                    <div className="font-semibold text-indigo-900">Suggested answer structure</div>
                    <p className="mt-1 text-indigo-800">{selectedCluster.ai_draft}</p>
                    <div className="mt-3 flex gap-2">
                      <input
                        value={researchUrl}
                        onChange={(e) => setResearchUrl(e.target.value)}
                        placeholder="Seller policy URL"
                        className="flex-1 rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 text-xs"
                      />
                      <button
                        type="button"
                        disabled={user.role==="viewer"} onClick={() => runResearch().catch(e=>setBanner(e.message))}
                        className="inline-flex items-center gap-1 rounded-lg bg-white px-3 py-1.5 font-medium text-indigo-800 shadow-xs hover:bg-indigo-100"
                      >
                        <FileSearch className="h-3.5 w-3.5" /> Fetch Policy
                      </button>
                    </div>
                  </div></details>}

                  {/* Resolve Form */}
                  <fieldset disabled={checking || user.role==="viewer" || (selectedCluster.cause_class==="TRANSIENT" && !clusterEvents.some(e=>e.signal_type==="empty_search"))}>
                  <form onChange={()=>{setPreviewResult(null);setReplaceAck(false)}} onSubmit={submitResolveAndPreview} className="space-y-3 text-xs">
                    <div>
                      <label htmlFor="ans-text" className="block font-semibold text-slate-700">
                        {useStrategy?"Reviewer guidance (describe the condition and action)":"Answer for shoppers"}
                      </label>
                      <textarea
                        id="ans-text"
                        rows={3}
                        value={answerText}
                        onChange={(e) => setAnswerText(e.target.value)}
                        placeholder={replyOnly(selectedCluster) ? "Write a helpful reply and explain what the shopper can do next." : "Enter the verified seller policy and any exceptions."}
                        className="mt-1 w-full rounded-lg border border-slate-300 p-2.5 text-sm"
                        required
                      />
                    </div>
                    {["SEARCH_MISS","TRANSIENT"].includes(selectedCluster.cause_class) && <div className="rounded-xl border border-indigo-200 bg-indigo-50/50 p-4">
  <label className="flex items-center gap-2 text-sm font-semibold"><input type="checkbox" checked={useStrategy} onChange={e=>{setUseStrategy(e.target.checked);setPreviewResult(null)}} /> Teach a reusable search strategy</label>
  {useStrategy && <>
  <p className="my-2 leading-5">Describe the condition and feature above. Review every field before preview. Use comma-separated lists. Only the fields below change searches. Your note stays internal.</p>
  <button type="button" className="mb-3 rounded-lg bg-indigo-700 px-3 py-2 text-white disabled:opacity-50" disabled={drafting || answerText.trim().length<5} onClick={async()=>{
    const id=selectedCluster.id;
    setDrafting(true);
    try {
      const draft=await adminFetch<Record<string,unknown>>(`/api/admin/v1/clusters/${id}/suggest-rule`,token,{method:"POST",body:JSON.stringify({answer_text:answerText,search_subject:searchSubject})});
      if(draftId.current!==id)return;
      setFields(Object.fromEntries(Object.entries(draft).map(([k,v])=>[k,Array.isArray(v)?v.join(", "):String(v??"")])));
      setBanner("Draft ready. Verify the product scope, condition and action before preview.");
    }catch{setBanner("No verified draft available. Enter the strategy manually.")}
    finally{setDrafting(false)}
  }}>{drafting?"Drafting…":"Suggest fields from guidance"}</button>
  <div className="grid grid-cols-2 gap-3">{Object.entries({products:"Equivalent products",attribute:"Condition label",unit:"Unit for numeric range",values:"Condition phrases instead of range",minimum:"Minimum (inclusive)",maximum:"Maximum (inclusive)",search_terms:"Add these search terms",evidence:"Measurement to check",evidence_units:"Accepted measurement units",evidence_terms:"Exact listing phrases (text evidence)",evidence_minimum:"Minimum measurement (optional)"}).map(([k,label])=>
    <label key={k} className="font-medium">{label}<input className="mt-1 block w-full rounded-lg border p-2" type={["minimum","maximum","evidence_minimum"].includes(k)?"number":"text"} step="any" required={["products","attribute","evidence"].includes(k)||(!fields.values?.trim()&&["unit","minimum","maximum"].includes(k))||(k==="evidence_units"&&!fields.evidence_terms?.trim())||(k==="evidence_terms"&&!fields.evidence_units?.trim())} value={fields[k]??""} onChange={e=>{setFields({...fields,[k]:e.target.value});setPreviewResult(null)}}/></label>)}</div>
  <p className="mt-3">Keep the shopper’s filters. Choose numeric units or exact listing phrases, then show evidence and flag unverified suitability.</p>
  </>}
</div>}
                    {selectedCluster.product_overview && <p className="rounded-lg bg-indigo-50 p-3 text-indigo-900">Verify features for this exact product. This answer applies to equivalent feature questions for this listing only. Price and stock still come from the seller.</p>}
                    <p className="text-slate-600">{scopeLevel==="product"?"Only this product":scopeLevel==="global"?"Across this store":"Applies to "+[scopeLevel.includes("seller")&&selectedCluster.seller,scopeLevel.includes("category")&&selectedCluster.category].filter(Boolean).join(" · ")} · Leave out live prices and stock.</p>
                    {selectedCluster.cause_class==="KNOWLEDGE_MISSING" && lessonType==="policy" && scopeLevel==="seller_category" && /\b(returns?|returning|returned|wapas|refunds?)\b/i.test(selectedCluster.representative_question) && <div className="rounded-lg bg-indigo-50 p-3">
                      <label className="flex gap-2 items-center font-semibold"><input type="checkbox" checked={calculateReturn} onChange={e=>setCalculateReturn(e.target.checked)}/> Check days since delivery</label>
                      {calculateReturn && <p className="mt-2">Start with “Returns are accepted within N days of delivery” and replace N with the verified number. Include any conditions. This explains timing only and never approves a return.</p>}
                    </div>}
                    <details className="space-y-3 rounded-lg border p-3"><summary className="font-medium text-slate-700">Review settings</summary>
                    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                      <div>
                        <label className="block font-semibold text-slate-700">Lesson Type</label>
                        <select
                          disabled={replyOnly(selectedCluster)||selectedCluster.product_overview} value={lessonType}
                          onChange={(e) => setLessonType(e.target.value)}
                          className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5"
                        >
                          <option value="policy">{replyOnly(selectedCluster) ? "Approved reply" : "Fact / Policy"}</option>
                          <option value="behavior_rule">Behaviour Rule</option>
                          <option value="example">Worked Example</option>
                          <option value="not_teachable">Not teachable (Needs tool)</option>
                        </select>
                      </div>
                      <div>
                        <label className="block font-semibold text-slate-700">Scope</label>
                        <select
                          disabled={replyOnly(selectedCluster)||selectedCluster.product_overview} value={scopeLevel}
                          onChange={(e) => setScopeLevel(e.target.value)}
                          className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5"
                        >
                          <option value="seller_category">Seller + Category</option>
                          <option value="seller">Seller only</option>
                          <option value="category">Category only</option>
                          <option value="product">Single Product</option>
                          <option value="global">{replyOnly(selectedCluster) ? "This question and aliases" : "Global"}</option>
                        </select>
                      </div>
                      <div>
                        <label className="block font-semibold text-slate-700">Risk Level</label>
                        <select
                          value={riskLevel}
                          onChange={(e) => setRiskLevel(e.target.value)}
                          className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5"
                        >
                          <option value="normal">Normal</option>
                          <option value="high">High (2nd Approver)</option>
                        </select>
                      </div>
                      <div>
                        <label className="block font-semibold text-slate-700">Valid Until</label>
                        <input
                          type="date"
                          value={validUntil}
                          onChange={(e) => setValidUntil(e.target.value)}
                          className="mt-1 w-full rounded-lg border border-slate-300 px-2 py-1.5"
                        />
                      </div>
                    </div>

                    <div className="grid gap-3 sm:grid-cols-2">
                      {scopeLevel.includes("seller") && <label>Seller<input required className="mt-1 w-full rounded-lg border p-2" value={selectedCluster.seller || ""} onChange={e=>setSelectedCluster({...selectedCluster,seller:e.target.value})}/></label>}
                      {scopeLevel.includes("category") && <label>Category<input required className="mt-1 w-full rounded-lg border p-2" value={selectedCluster.category || ""} onChange={e=>setSelectedCluster({...selectedCluster,category:e.target.value})}/></label>}
                      {scopeLevel==="product" && <label>Product ID<input readOnly={selectedCluster.product_overview} required type="number" min="1" className="mt-1 w-full rounded-lg border p-2" value={selectedCluster.product_id || ""} onChange={e=>setSelectedCluster({...selectedCluster,product_id:Number(e.target.value)})}/></label>}
                    </div>
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <div>
                        <label className="block font-semibold text-slate-700">Source References</label>
                        <input
                          value={sourceRefs}
                          onChange={(e) => setSourceRefs(e.target.value)}
                          className="mt-1 w-full rounded-lg border border-slate-300 px-2.5 py-1.5"
                        />
                      </div>
                      <div>
                        <label className="block font-semibold text-slate-700">
                          Extra Paraphrases / Aliases (one per line)
                        </label>
                        <textarea
                          rows={1}
                          disabled={["SEARCH_MISS","TRANSIENT"].includes(selectedCluster.cause_class)} value={extraAliases}
                          onChange={(e) => setExtraAliases(e.target.value)}
                          className="mt-1 w-full rounded-lg border border-slate-300 px-2.5 py-1.5"
                        />
                      </div>
                    </div>

                    </details>
                    <div className="flex flex-wrap items-center gap-3">
                      <button
                        type="submit"
                        disabled={checking}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-700 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-800 disabled:opacity-60"
                      >
                        <Eye className="h-4 w-4" />
                        {checking ? "Checking your answer against the full test suite…" : "Check answer"}
                      </button>
                      {banner && (
                        <span role="status" className={`text-xs font-medium ${banner.startsWith("Error:") ? "text-red-700" : "text-indigo-800"}`}>
                          {banner}
                        </span>
                      )}
                    </div>
                  </form></fieldset>

                  {/* Preview Gates & Release Controls */}
                  {previewResult && (
                    <div className="space-y-4 rounded-xl border border-slate-200 bg-slate-50 p-4">
                      <div className="flex items-center justify-between">
                        <h3 className="text-sm font-bold text-slate-900">
                          Answer review
                        </h3>
                        <span
                          className={`rounded-full px-3 py-0.5 text-xs font-bold ${
                            previewResult.passed ? "bg-emerald-100 text-emerald-800" : "bg-red-100 text-red-800"
                          }`}
                        >
                          {previewResult.passed ? "All checks passed" : "Needs changes"}
                        </span>
                      </div>

                      {previewResult.conflict?.decision !== "new" && (
                        <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-xs">
                          <div className="flex items-center gap-1.5 font-bold text-amber-900">
                            <AlertTriangle className="h-4 w-4" /> Conflict Detected:{" "}
                            {previewResult.conflict.decision.toUpperCase()} (vs #{previewResult.conflict.conflicting_entry_id})
                          </div>
                          <div className="mt-2 grid grid-cols-2 gap-2">
                            <div className="rounded bg-white p-2">
                              <strong>Existing Active:</strong>
                              <p className="mt-1">{previewResult.conflict.conflicting_statement}</p>
                            </div>
                            <div className="rounded bg-white p-2">
                              <strong>New Candidate:</strong>
                              <p className="mt-1">{previewResult.statement}</p>
                            </div>
                          </div>
                          <label className="mt-2 flex items-center gap-2 font-medium text-amber-950">
                            <input
                              type="checkbox"
                              checked={replaceAck}
                              onChange={(e) => setReplaceAck(e.target.checked)}
                            />
                            Confirm replacing active entry #{previewResult.conflict.conflicting_entry_id}
                          </label>
                        </div>
                      )}

                      <details open={!previewResult.passed} className="space-y-3 text-sm"><summary>Test results and rollout options</summary>
                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                        {previewResult.gate_results.map((g: any) => (
                          <div key={g.gate} className="flex items-start gap-2 rounded-lg bg-white p-2.5 text-xs shadow-2xs">
                            {g.passed ? (
                              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
                            ) : (
                              <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />
                            )}
                            <div>
                              <div className="font-semibold text-slate-800">{g.gate}</div>
                              <div className="text-[11px] text-slate-500">
                                {g.details} (Target: {g.target})
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>

                      <div className="grid grid-cols-1 gap-3 text-xs md:grid-cols-2">
                        <div className="rounded-lg bg-white p-3">
                          <div className="font-semibold text-slate-800">
                            Replay questions and answers ({previewResult.scores.paraphrase_cases.length})
                          </div>
                          <ul className="mt-1.5 max-h-40 space-y-1 overflow-y-auto">
                            {previewResult.scores.paraphrase_cases.map((pc: any, i: number) => (
                              <li key={i} className="flex items-center justify-between gap-2">
                                <span className="min-w-0 break-words">{pc.question}<span className="block text-slate-600">{pc.final_reply}</span></span>
                                <span className={pc.passed ? "font-semibold text-emerald-700" : "text-red-700"}>
                                  {pc.passed ? "PASS" : "FAIL"}
                                </span>
                              </li>
                            ))}
                          </ul>
                        </div>
                        <div className="rounded-lg bg-white p-3">
                          <div className="font-semibold text-slate-800">
                            Negative Controls ({previewResult.scores.negative_cases.length})
                          </div>
                          <ul className="mt-1.5 max-h-40 space-y-1 overflow-y-auto">
                            {previewResult.scores.negative_cases.map((nc: any, i: number) => (
                              <li key={i} className="flex items-center justify-between gap-2">
                                <span className="truncate">
                                  [{nc.kind}] {nc.seller} {nc.category}
                                </span>
                                <span className={nc.passed ? "font-semibold text-emerald-700" : "text-red-700"}>
                                  {nc.passed ? "ISOLATED" : "LEAK"}
                                </span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      </div>

                      {shadowDiffs && (
                        <div className="rounded-lg bg-white p-3 text-xs">
                          <div className="font-semibold text-slate-800">
                            Shadow Replay Diffs ({shadowDiffs.length} recent customer turns)
                          </div>
                          <ul className="mt-1 max-h-32 space-y-1 overflow-y-auto">
                            {shadowDiffs.map((sd, idx) => (
                              <li key={idx} className="border-b border-slate-100 py-1">
                                <strong>Turn #{sd.turn_id}:</strong> {sd.question} →{" "}
                                {sd.changed ? "Reply updated with new policy" : "Unchanged"}
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}

                      <div className="flex flex-wrap gap-2">
                        <button
                          type="button"
                          onClick={() => runShadow().catch(e=>setBanner(e.message))}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium hover:bg-slate-100"
                        >
                          <Play className="h-3.5 w-3.5" /> 1. Shadow Replay
                        </button>
                        <button
                          type="button"
                          onClick={() => runCanary(previewResult.knowledge_entry_id).catch(e=>setBanner(e.message))}
                          disabled={!previewResult.passed}
                          className="rounded-lg border border-indigo-300 bg-indigo-50 px-3 py-1.5 text-xs font-medium text-indigo-800 disabled:opacity-50"
                        >
                          2. Canary (20%)
                        </button></div></details><div>
                        <button
                          type="button"
                          onClick={() =>
                            activateEntry(
                              previewResult.knowledge_entry_id,
                              replaceAck ? previewResult.conflict?.conflicting_entry_id : null
                            )
                          }
                          disabled={
                            !previewResult.passed ||
                            (previewResult.conflict?.decision !== "new" && !replaceAck)
                          }
                          className="rounded-lg bg-emerald-700 px-4 py-1.5 text-xs font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
                        >
                          Publish answer
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        )}

        {/* TAB 2: Tool Requests */}
        {tab === "tool_requests" && (
          <div className="rounded-2xl border border-slate-200 bg-white p-6">
            <h2 className="text-base font-semibold">Engineering Backlog · Tool Requests (`TOOL_MISSING`)</h2>
            <p className="mt-1 text-xs text-slate-500">
              Requests that require a missing capability or permission are isolated here and never taught as text policies.
            </p>
            <div className="mt-4 space-y-3">
              {toolRequests.map((tr) => (
                <div key={tr.id} className="flex items-center justify-between rounded-xl border border-slate-200 p-4 text-sm">
                  <div>
                    <div className="font-semibold">{tr.latest_question || tr.representative_question}</div>
                    <div className="text-xs text-slate-500">
                      Seen {tr.count} time(s) · {tr.status} · {new Date(tr.last_seen).toLocaleString()}
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={user.role==="viewer" || tr.status!=="open"} onClick={() => closeCluster(tr.id, "Engineering backlog tracked")}
                    className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs hover:bg-slate-50"
                  >
                    Mark Tracked
                  </button>
                </div>
              ))}
              {toolRequests.length === 0 && <p className="text-xs text-slate-500">No tool requests yet.</p>}
            </div>
          </div>
        )}

        {/* TAB 3: Audio Issues */}
        {tab === "audio_issues" && (
          <div className="rounded-2xl border border-slate-200 bg-white p-6">
            <h2 className="text-base font-semibold">Voice Audio Issues (`ASR_ERROR`)</h2>
            <p className="mt-1 text-xs text-slate-500">
              Low-confidence voice transcripts are isolated here so misheard speech is never misclassified as a knowledge gap.
            </p>
            <div className="mt-4 space-y-2">
              {audioData.low_confidence_turns.map((t) => (
                <div key={t.id} className="flex items-center justify-between rounded-lg border border-slate-200 px-4 py-2.5 text-xs">
                  <span>
                    <strong>Turn #{t.id}:</strong> “{t.transcript}”
                  </span>
                  <span className="rounded bg-amber-100 px-2 py-0.5 font-mono text-amber-900">
                    conf={t.asr_confidence}
                  </span>
                </div>
              ))}
              {audioData.low_confidence_turns.length === 0 && (
                <p className="text-xs text-slate-500">No low-confidence audio events recorded.</p>
              )}
            </div>
          </div>
        )}

        {/* TAB 4: Knowledge Base */}
        {tab === "knowledge" && (
          <div className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold">Knowledge Store, Behaviour Rules & Examples</h2>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={user.role==="viewer"} onClick={async () => {
                    const res = await adminFetch<any>("/api/admin/v1/hygiene/sweep", token, { method: "POST" });
                    setBanner(`Staleness sweep: ${res.expired_retired.length} expired retired.`);
                    await loadAll(token);
                  }}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-3 py-1.5 text-xs hover:bg-slate-50"
                >
                  <Archive className="h-3.5 w-3.5" /> Run Staleness Sweep
                </button>
                <button
                  type="button"
                  disabled={user.role==="viewer"} onClick={async () => {
                    const res = await adminFetch<any>("/api/admin/v1/hygiene/compact", token, { method: "POST" });
                    setBanner(`Compaction complete: ${res.core_tokens} core tokens, merged ${res.merged_rule_ids.length} rules.`);
                    await loadAll(token);
                  }}
                  className="inline-flex items-center gap-1 rounded-lg bg-indigo-700 px-3 py-1.5 text-xs font-medium text-white"
                >
                  <Activity className="h-3.5 w-3.5" /> Run Compaction Job
                </button>
              </div>
            </div>

            <div className="space-y-2">
              {kbData.knowledge_entries.map((k: any) => (
                <div key={k.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 p-4 text-xs">
                  <div className="max-w-3xl">
                    <div className="flex items-center gap-2">
                      <span className="font-mono font-bold text-slate-700">K:{k.id}</span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                          k.status === "active"
                            ? "bg-emerald-100 text-emerald-800"
                            : k.status === "retired"
                              ? "bg-slate-200 text-slate-700"
                              : "bg-amber-100 text-amber-900"
                        }`}
                      >
                        {k.status}
                      </span>
                      <span className="text-slate-500">
                        v{k.version} · uses={k.usage_count} · valid until {k.valid_until || "permanent"}
                      </span>
                    </div>
                    <p className="mt-1 text-sm font-medium text-slate-900">{k.statement}</p>
                    <div className="mt-1 text-slate-500">Scope: {JSON.stringify(k.scope)}</div>
                  </div>

                  <div className="flex gap-2">
                    {k.status === "pending_approval" && user.role === "reviewer" && (
                      <button
                        type="button"
                        onClick={() => approveHighRisk(k.id)}
                        className="rounded-lg bg-emerald-700 px-3 py-1.5 font-semibold text-white"
                      >
                        Reviewer Approve
                      </button>
                    )}
                    {k.status === "active" && (
                      <button
                        type="button"
                        disabled={user.role==="viewer"} onClick={() => rollbackEntry(k.id).catch(e=>setBanner(e.message))}
                        className="inline-flex items-center gap-1 rounded-lg border border-red-300 px-3 py-1.5 font-medium text-red-700 hover:bg-red-50"
                      >
                        <RotateCcw className="h-3.5 w-3.5" /> Rollback
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* TAB 5: Releases & Evals */}
        {tab === "releases" && (
          <div className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6">
            <div className="flex items-center justify-between">
              <div>
                <h2 className="text-base font-semibold">Releases & Eval Gate Runs</h2>
                <p className="text-xs text-slate-500">Total generated eval cases stored: {evalData.eval_cases_count}</p>
              </div>
              <button
                type="button"
                disabled={user.role==="viewer"} onClick={async () => {
                  const res = await adminFetch<any>("/api/admin/v1/judge/run", token, { method: "POST" });
                  setBanner(
                    `Offline judge sampled ${res.judge_run.sampled_turns} turns (${res.judge_run.silent_failures_found} silent failures). Calibration agreement: ${res.calibration.agreement}`
                  );
                }}
                className="rounded-lg bg-indigo-700 px-3 py-1.5 text-xs font-medium text-white"
              >
                Run Offline Judge Sample
              </button>
            </div>
            <div className="space-y-3">
              {evalData.runs.map((r) => (
                <div key={r.id} className="rounded-xl border border-slate-200 p-4 text-xs">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold">
                      Eval Run #{r.id} · {r.target_type} #{r.target_id}
                    </span>
                    <span className={r.passed ? "font-bold text-emerald-700" : "font-bold text-red-700"}>
                      {r.passed ? "PASSED" : "FAILED"}
                    </span>
                  </div>
                  <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
                    {r.gate_results.map((g: any, idx: number) => (
                      <div key={idx} className="rounded bg-slate-50 p-2">
                        <div className="font-medium">{g.gate}</div>
                        <div className="text-slate-500">{g.passed ? "PASS" : "FAIL"} · {g.score}</div>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* TAB 6: Analytics & Section 11.4 Chart */}
        {tab === "analytics" && analytics && (
          <div className="space-y-6">
            <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
              {[
                ["Assistant Turns", analytics.kpis.total_assistant_turns],
                ["Open Clusters", analytics.kpis.open_clusters],
                ["Resolved Clusters", analytics.kpis.resolved_clusters],
                ["Unanswered turns", analytics.kpis.unanswered_turns],
                ["Needs answer", analytics.kpis.needs_answer],
                ["Gap rate", (analytics.kpis.gap_rate*100).toFixed(1)+"%"],
                ["Repeat gap rate", (analytics.kpis.repeat_gap_rate*100).toFixed(1)+"%"],
                ["p50 / p95 Latency", `${analytics.kpis.p50_latency_ms} / ${analytics.kpis.p95_latency_ms} ms`],
                ["Core Prompt Tokens", `${analytics.kpis.core_prompt_tokens} (flat)`],
                ["Knowledge Freshness", `${analytics.kpis.knowledge_freshness_pct}%`],
              ].map(([label, val]) => (
                <div key={String(label)} className="rounded-xl border border-slate-200 bg-white p-4">
                  <div className="text-xs text-slate-500">{label}</div>
                  <div className="mt-1 text-xl font-bold text-slate-900">{val}</div>
                </div>
              ))}
            </div>

            <div className="rounded-2xl border border-slate-200 bg-white p-6">
              <h2 className="text-base font-semibold">
                Recent issues
              </h2>
              <p className="text-xs text-slate-600 my-2">Unanswered turns count missing knowledge and behaviour gaps. Clarifications are excluded. Repeats count subsequent turns in the same cluster. Declined requests, audio issues and tool errors are tracked separately.</p>
              <div className="flex gap-2 flex-wrap mb-3">{Object.entries(analytics.by_cause||{}).map(([cause,n])=><span key={cause} className="rounded bg-indigo-50 text-indigo-900 px-2 py-1 text-xs">{cause.replaceAll("_"," ")} · {String(n)}</span>)}</div>
              {(analytics.recent_signals||[]).map((row:any,i:number)=><div key={i} className="grid sm:grid-cols-[11rem_1fr] border-t py-2 text-sm"><strong className="text-xs text-slate-600">{row.cause.replaceAll("_"," ")}</strong><span>{row.question}</span></div>)}
              {!analytics.recent_signals?.length && <p>No issues recorded yet.</p>}
            </div>
            <div className="rounded-2xl border border-slate-200 bg-white p-6">
              <h2 className="text-base font-semibold">
                Offline learning experiment
              </h2>
              <p className="mt-1 text-xs text-slate-500">
                Measured end-to-end AgentOrchestrator execution at 10, 50 and 100 lessons across unseen held-out phrasings (including teen backpack behaviour transfer, Hinglish paraphrases, and adult / cross-seller negative controls).
              </p>

              <div className="mt-4 overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-200 text-slate-500">
                    <tr>
                      <th className="py-2">Lessons</th>
                      <th className="py-2">Agent</th>
                      <th className="py-2">Generalisation %</th>
                      <th className="py-2">Over-Generalisation %</th>
                      <th className="py-2">Prompt Tokens</th>
                      <th className="py-2">p95 Latency (ms)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {analytics.experiment_11_4.map((row: any, idx: number) => (
                      <tr key={idx} className="border-b border-slate-100">
                        <td className="py-2 font-mono">{row.lessons}</td>
                        <td className="py-2 font-semibold">{row.agent}</td>
                        <td className="py-2">
                          <div className="flex items-center gap-2">
                            <div className="h-2 w-24 rounded bg-slate-100">
                              <div
                                className="h-2 rounded bg-indigo-600"
                                style={{ width: `${Math.min(100, row.generalisation_pct)}%` }}
                              />
                            </div>
                            <span>{row.generalisation_pct}%</span>
                          </div>
                        </td>
                        <td className="py-2 text-amber-800">{row.over_generalisation_pct}%</td>
                        <td className="py-2 font-mono">{row.prompt_tokens}</td>
                        <td className="py-2 font-mono">{row.p95_latency_ms}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}

        {/* TAB 7: Audit Log */}
        {tab === "audit" && (
          <div className="rounded-2xl border border-slate-200 bg-white p-6">
            <h2 className="text-base font-semibold">Append-Only Release & Governance Audit Log</h2>
            <div className="mt-4 space-y-2 text-xs">
              {auditLogs.map((a) => (
                <details key={a.id} className="rounded-lg border border-slate-200 p-3">
                  <summary className="cursor-pointer font-medium text-slate-900">
                    #{a.id} · {a.action} · {a.object_type} #{a.object_id ?? "-"} · by {a.actor_email} · {a.ts}
                  </summary>
                  <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <pre className="overflow-x-auto rounded bg-slate-50 p-2 text-[11px]">
                      Before: {JSON.stringify(a.before_json, null, 2)}
                    </pre>
                    <pre className="overflow-x-auto rounded bg-slate-50 p-2 text-[11px]">
                      After: {JSON.stringify(a.after_json, null, 2)}
                    </pre>
                  </div>
                </details>
              ))}
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
