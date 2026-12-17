import { useEffect, useMemo, useRef, useState } from 'react';
import { CardSheet } from './components/CardSheet';
import { ExportSheet } from './components/ExportSheet';
import { HomeView } from './components/HomeView';
import { WalkView } from './components/WalkView';
import { buildSessionZip, downloadZipBlob, shareOrDownloadZip } from './lib/exportPackage';
import {
  deleteBlob,
  deleteSession,
  getBlob,
  listSessions,
  putBlob,
  saveSession,
} from './lib/fieldDb';
import { compressPhotoFile, extensionFromMime, pickAudioMimeType } from './lib/mediaUtils';
import type { FieldAttachmentMeta, FieldCard, FieldCardKind, FieldSession } from './types';

function newId(prefix: string): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${prefix}_${crypto.randomUUID().slice(0, 8)}`;
  }
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
}

function createEmptySession(title = '现场调研草图'): FieldSession {
  const now = new Date().toISOString();
  return {
    version: '1.0',
    id: newId('fs'),
    title,
    factoryName: '',
    productFamily: '',
    confidentialMode: false,
    branches: ['主线'],
    globalNotes: '',
    cards: [],
    createdAt: now,
    updatedAt: now,
  };
}

export function App() {
  const [sessions, setSessions] = useState<FieldSession[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [screen, setScreen] = useState<'home' | 'walk'>('home');
  const [activeBranch, setActiveBranch] = useState<string>('主线');
  const [editingCardId, setEditingCardId] = useState<string | null>(null);
  const [exportOpen, setExportOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [online, setOnline] = useState(() =>
    typeof navigator !== 'undefined' ? navigator.onLine : true,
  );
  const [toast, setToast] = useState<{ text: string; tone: 'info' | 'success' | 'error' } | null>(
    null,
  );
  const [blobUrls, setBlobUrls] = useState<Record<string, string>>({});

  // 短语音录制状态
  const [recordingCardId, setRecordingCardId] = useState<string | null>(null);
  const [recordingSec, setRecordingSec] = useState(0);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const recordChunksRef = useRef<BlobPart[]>([]);
  const recordTimerRef = useRef<number | undefined>(undefined);
  const recordStartRef = useRef(0);

  const sessionsRef = useRef<FieldSession[]>([]);
  const blobUrlsRef = useRef<Record<string, string>>({});

  const showToast = (text: string, tone: 'info' | 'success' | 'error' = 'info') => {
    setToast({ text, tone });
  };

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 3500);
    return () => window.clearTimeout(t);
  }, [toast]);

  useEffect(() => {
    const onOnline = () => setOnline(true);
    const onOffline = () => setOnline(false);
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    return () => {
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const list = await listSessions();
        if (cancelled) return;
        if (list.length === 0) {
          const starter = createEmptySession('产线现场调研 1');
          await saveSession(starter);
          if (cancelled) return;
          sessionsRef.current = [starter];
          setSessions([starter]);
          setActiveSessionId(starter.id);
        } else {
          sessionsRef.current = list;
          setSessions(list);
          setActiveSessionId(list[0].id);
        }
      } catch {
        const fallback = createEmptySession('产线现场调研 1');
        sessionsRef.current = [fallback];
        setSessions([fallback]);
        setActiveSessionId(fallback.id);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const activeSession = useMemo(
    () => sessions.find((s) => s.id === activeSessionId) ?? null,
    [sessions, activeSessionId],
  );

  const editingCard = useMemo(
    () =>
      activeSession && editingCardId
        ? (activeSession.cards.find((c) => c.id === editingCardId) ?? null)
        : null,
    [activeSession, editingCardId],
  );

  // 为当前会话的附件管理 ObjectURL
  useEffect(() => {
    let cancelled = false;
    const needed = new Set<string>();
    if (activeSession) {
      for (const c of activeSession.cards) {
        for (const att of c.attachments) {
          needed.add(att.id);
        }
      }
    }

    void (async () => {
      const next: Record<string, string> = {};
      for (const [id, url] of Object.entries(blobUrlsRef.current)) {
        if (needed.has(id)) {
          next[id] = url;
        } else {
          URL.revokeObjectURL(url);
        }
      }
      for (const id of needed) {
        if (!next[id]) {
          const blob = await getBlob(id).catch(() => undefined);
          if (blob && !cancelled) {
            next[id] = URL.createObjectURL(blob);
          }
        }
      }
      if (!cancelled) {
        blobUrlsRef.current = next;
        setBlobUrls(next);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [activeSession]);

  useEffect(() => {
    return () => {
      for (const url of Object.values(blobUrlsRef.current)) {
        URL.revokeObjectURL(url);
      }
    };
  }, []);

  const mutateSession = (
    targetSessionId: string,
    updater: (prev: FieldSession) => FieldSession,
  ) => {
    const nextList = sessionsRef.current.map((s) => {
      if (s.id !== targetSessionId) return s;
      const updated: FieldSession = {
        ...updater(s),
        updatedAt: new Date().toISOString(),
      };
      void saveSession(updated);
      return updated;
    });
    sessionsRef.current = nextList;
    setSessions(nextList);
  };

  const handleCreateSession = async () => {
    const label = window.prompt('请输入现场调研名称', `产线现场调研 ${sessions.length + 1}`);
    if (!label?.trim()) return;
    const created = createEmptySession(label.trim());
    await saveSession(created).catch(() => undefined);
    const nextList = [created, ...sessionsRef.current];
    sessionsRef.current = nextList;
    setSessions(nextList);
    setActiveSessionId(created.id);
    setActiveBranch('主线');
    setEditingCardId(null);
    setScreen('walk');
  };

  const handleOpenSession = (sessionId: string) => {
    setActiveSessionId(sessionId);
    setActiveBranch('主线');
    setEditingCardId(null);
    setExportOpen(false);
    setScreen('walk');
  };

  const handleDeleteSession = async (sessionId: string) => {
    const target = sessionsRef.current.find((s) => s.id === sessionId);
    if (!target) return;
    if (!window.confirm(`确定删除调研「${target.title}」及其本地附件？`)) return;
    for (const card of target.cards) {
      for (const att of card.attachments) {
        await deleteBlob(att.id).catch(() => undefined);
      }
    }
    await deleteSession(sessionId).catch(() => undefined);
    const remaining = sessionsRef.current.filter((s) => s.id !== sessionId);
    sessionsRef.current = remaining;
    setSessions(remaining);
    if (activeSessionId === sessionId) {
      setActiveSessionId(remaining[0]?.id ?? null);
    }
  };

  const handleAddBranch = () => {
    if (!activeSession) return;
    const raw = window.prompt('输入支线名称（如：外购件支线、子装配线）');
    const clean = raw?.trim();
    if (!clean) return;
    if (!activeSession.branches.includes(clean)) {
      mutateSession(activeSession.id, (s) => ({
        ...s,
        branches: [...s.branches, clean],
      }));
    }
    setActiveBranch(clean);
  };

  const handleAddCard = (kind: FieldCardKind) => {
    if (!activeSession) return;
    const sameCount = activeSession.cards.filter((c) => c.kind === kind).length + 1;
    const defaultNames: Record<FieldCardKind, string> = {
      process: `工序 ${sameCount}`,
      inventory: `在制缓冲 ${sameCount}`,
      supermarket: `拉动超市 ${sameCount}`,
      transport: `厂内搬运 ${sameCount}`,
      observation: `现场异常 ${sameCount}`,
    };
    const card: FieldCard = {
      id: newId('card'),
      kind,
      name: defaultNames[kind],
      branch: activeBranch,
      flowToNext: 'unknown',
      ctSamplesSec: [],
      operators: kind === 'process' ? 1 : undefined,
      machines: kind === 'process' ? 1 : undefined,
      wipQuantity: undefined,
      wipFormulaNote: '',
      transportNote: '',
      severity: '中',
      notes: '',
      attachments: [],
    };
    mutateSession(activeSession.id, (s) => ({
      ...s,
      cards: [...s.cards, card],
    }));
    setEditingCardId(card.id);
  };

  const handleUpdateCard = (cardId: string, patch: Partial<FieldCard>) => {
    if (!activeSession) return;
    mutateSession(activeSession.id, (s) => ({
      ...s,
      cards: s.cards.map((c) => (c.id === cardId ? { ...c, ...patch } : c)),
    }));
  };

  const handleDeleteCard = (cardId: string) => {
    if (!activeSession) return;
    const target = activeSession.cards.find((c) => c.id === cardId);
    if (target) {
      for (const att of target.attachments) {
        void deleteBlob(att.id);
      }
    }
    mutateSession(activeSession.id, (s) => ({
      ...s,
      cards: s.cards.filter((c) => c.id !== cardId),
    }));
    setEditingCardId(null);
  };

  const handleMoveCard = (cardId: string, dir: -1 | 1) => {
    if (!activeSession) return;
    const branchIndices = activeSession.cards
      .map((c, idx) => ({ c, idx }))
      .filter((item) => item.c.branch === activeBranch);
    const pos = branchIndices.findIndex((item) => item.c.id === cardId);
    const swapPos = pos + dir;
    if (pos < 0 || swapPos < 0 || swapPos >= branchIndices.length) return;
    const i1 = branchIndices[pos].idx;
    const i2 = branchIndices[swapPos].idx;
    mutateSession(activeSession.id, (s) => {
      const next = [...s.cards];
      [next[i1], next[i2]] = [next[i2], next[i1]];
      return { ...s, cards: next };
    });
  };

  const handlePhotoSelected = async (cardId: string, file: File) => {
    const sid = activeSession?.id;
    if (!sid) return;
    try {
      const compressed = await compressPhotoFile(file);
      const attId = newId('att');
      const mime = compressed.type || file.type || 'image/jpeg';
      const ext = extensionFromMime(mime, 'photo');
      await putBlob(attId, compressed);
      const meta: FieldAttachmentMeta = {
        id: attId,
        kind: 'photo',
        name: file.name || `photo_${attId}.${ext}`,
        mimeType: mime,
        sizeBytes: compressed.size,
        createdAt: new Date().toISOString(),
        zipPath: `media/${attId}.${ext}`,
      };
      mutateSession(sid, (s) => ({
        ...s,
        cards: s.cards.map((c) =>
          c.id === cardId ? { ...c, attachments: [...c.attachments, meta] } : c,
        ),
      }));
      showToast('照片已压缩保存至本机', 'success');
    } catch {
      showToast('照片保存失败，请重试', 'error');
    }
  };

  const handleStartRecording = async (cardId: string) => {
    const sid = activeSession?.id;
    if (!sid || recordingCardId) return;
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      showToast('当前环境不支持浏览器录音，请改用文字备注', 'error');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = pickAudioMimeType();
      const recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);
      recordChunksRef.current = [];
      recordStartRef.current = Date.now();
      setRecordingCardId(cardId);
      setRecordingSec(0);

      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) {
          recordChunksRef.current.push(ev.data);
        }
      };

      recorder.onstop = () => {
        window.clearInterval(recordTimerRef.current);
        stream.getTracks().forEach((track) => track.stop());
        const durationSec = Math.max(
          0.5,
          Number(((Date.now() - recordStartRef.current) / 1000).toFixed(1)),
        );
        const finalMime = recorder.mimeType || mimeType || 'audio/webm';
        const blob = new Blob(recordChunksRef.current, { type: finalMime });
        const attId = newId('aud');
        const ext = extensionFromMime(finalMime, 'audio');
        void putBlob(attId, blob).then(() => {
          const meta: FieldAttachmentMeta = {
            id: attId,
            kind: 'audio',
            name: `语音备忘_${durationSec.toFixed(0)}s.${ext}`,
            mimeType: finalMime,
            sizeBytes: blob.size,
            durationSec,
            createdAt: new Date().toISOString(),
            zipPath: `media/${attId}.${ext}`,
          };
          mutateSession(sid, (s) => ({
            ...s,
            cards: s.cards.map((c) =>
              c.id === cardId ? { ...c, attachments: [...c.attachments, meta] } : c,
            ),
          }));
          showToast(`已保存 ${durationSec.toFixed(1)}s 语音备忘`, 'success');
        });
        setRecordingCardId(null);
        setRecordingSec(0);
      };

      recorderRef.current = recorder;
      recorder.start();
      recordTimerRef.current = window.setInterval(() => {
        setRecordingSec(Math.floor((Date.now() - recordStartRef.current) / 1000));
      }, 250);
    } catch {
      showToast('无法获取麦克风权限（需 HTTPS 或 localhost），请改用文字备注', 'error');
      setRecordingCardId(null);
    }
  };

  const handleStopRecording = () => {
    if (recorderRef.current && recorderRef.current.state !== 'inactive') {
      recorderRef.current.stop();
    }
  };

  const handleRemoveAttachment = (cardId: string, attId: string) => {
    if (!activeSession) return;
    void deleteBlob(attId);
    mutateSession(activeSession.id, (s) => ({
      ...s,
      cards: s.cards.map((c) =>
        c.id === cardId
          ? { ...c, attachments: c.attachments.filter((a) => a.id !== attId) }
          : c,
      ),
    }));
  };

  const handleShareZip = async () => {
    if (!activeSession) return;
    setBusy(true);
    try {
      const { blob, file, filename } = await buildSessionZip(activeSession);
      const outcome = await shareOrDownloadZip(file, blob, filename, activeSession.title);
      setExportOpen(false);
      if (outcome === 'shared') {
        showToast(`已通过系统分享发送 ${filename}`, 'success');
      } else if (outcome === 'downloaded') {
        showToast(`已下载离线包 ${filename}，可拖入桌面端导入`, 'success');
      }
    } catch {
      showToast('导出数据包失败，请重试', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleDownloadZip = async () => {
    if (!activeSession) return;
    setBusy(true);
    try {
      const { blob, filename } = await buildSessionZip(activeSession);
      downloadZipBlob(blob, filename);
      setExportOpen(false);
      showToast(`已生成离线数据包：${filename}`, 'success');
    } catch {
      showToast('打包失败，请重试', 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={`mf-shell ${screen === 'walk' && activeSession ? 'has-dock' : ''}`}>
      {toast && (
        <div className={`mf-toast is-${toast.tone}`} role="status">
          {toast.text}
        </div>
      )}

      {screen === 'home' || !activeSession ? (
        <HomeView
          sessions={sessions}
          online={online}
          onCreateSession={() => void handleCreateSession()}
          onOpenSession={handleOpenSession}
          onDeleteSession={(id) => void handleDeleteSession(id)}
        />
      ) : (
        <WalkView
          session={activeSession}
          activeBranch={activeBranch}
          online={online}
          onBackHome={() => {
            setEditingCardId(null);
            setExportOpen(false);
            setScreen('home');
          }}
          onUpdateSession={(patch) =>
            mutateSession(activeSession.id, (s) => ({ ...s, ...patch }))
          }
          onToggleConfidential={() => {
            const nextVal = !activeSession.confidentialMode;
            mutateSession(activeSession.id, (s) => ({ ...s, confidentialMode: nextVal }));
            showToast(
              nextVal ? '已开启保密厂区模式，拍照录音已隐藏' : '已关闭保密模式',
              'info',
            );
          }}
          onSelectBranch={setActiveBranch}
          onAddBranch={handleAddBranch}
          onSetMergeTarget={(tailCardId, targetId) =>
            handleUpdateCard(tailCardId, { mergeIntoCardId: targetId })
          }
          onOpenCard={setEditingCardId}
          onMoveCard={handleMoveCard}
          onAddCard={handleAddCard}
          onOpenExport={() => setExportOpen(true)}
        />
      )}

      {screen === 'walk' && activeSession && editingCard && (
        <CardSheet
          card={editingCard}
          confidentialMode={activeSession.confidentialMode}
          blobUrls={blobUrls}
          recordingCardId={recordingCardId}
          recordingSec={recordingSec}
          onClose={() => setEditingCardId(null)}
          onDeleteCard={handleDeleteCard}
          onUpdateCard={handleUpdateCard}
          onPhotoSelected={(cid, file) => void handlePhotoSelected(cid, file)}
          onStartRecording={(cid) => void handleStartRecording(cid)}
          onStopRecording={handleStopRecording}
          onRemoveAttachment={handleRemoveAttachment}
        />
      )}

      {screen === 'walk' && activeSession && exportOpen && (
        <ExportSheet
          session={activeSession}
          busy={busy}
          onClose={() => setExportOpen(false)}
          onShareZip={() => void handleShareZip()}
          onDownloadZip={() => void handleDownloadZip()}
        />
      )}
    </div>
  );
}

export default App;
