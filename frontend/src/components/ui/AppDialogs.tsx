import { useEffect, useState } from 'react';
import * as AlertDialog from '@radix-ui/react-alert-dialog';
import * as Dialog from '@radix-ui/react-dialog';
import { X } from 'lucide-react';
import { useUiStore } from '../../store/useUiStore';

const SHORTCUT_ITEMS: Array<[string, string]> = [
  ['V / H', '选择 / 平移画布'],
  ['A', '展开 / 收起元素库'],
  ['Ctrl+S', '保存当前方案'],
  ['Ctrl+Z / Ctrl+Y', '撤销 / 重做操作'],
  ['Delete', '删除选中节点或连线'],
  ['Shift+L', '自动布局'],
  ['Shift+1', '适应画布视图'],
  ['T', '展开 / 收起时间梯'],
  ['D', '打开 / 关闭诊断抽屉'],
  ['?', '快捷键帮助'],
  ['Esc', '关闭抽屉、元素库或弹窗'],
];

export function AppDialogs() {
  const confirmModal = useUiStore((s) => s.confirmModal);
  const resolveConfirm = useUiStore((s) => s.resolveConfirm);
  const promptModal = useUiStore((s) => s.promptModal);
  const resolvePrompt = useUiStore((s) => s.resolvePrompt);
  const unsavedGuardModal = useUiStore((s) => s.unsavedGuardModal);
  const resolveUnsavedGuard = useUiStore((s) => s.resolveUnsavedGuard);
  const shortcutsHelpOpen = useUiStore((s) => s.shortcutsHelpOpen);
  const setShortcutsHelpOpen = useUiStore((s) => s.setShortcutsHelpOpen);

  const [draft, setDraft] = useState('');

  useEffect(() => {
    if (promptModal) {
      setDraft(promptModal.defaultValue ?? '');
    }
  }, [promptModal]);

  return (
    <>
      {/* 全局确认弹窗 */}
      <AlertDialog.Root
        open={Boolean(confirmModal)}
        onOpenChange={(open) => {
          if (!open && confirmModal) resolveConfirm(false);
        }}
      >
        <AlertDialog.Portal>
          <AlertDialog.Overlay className="rdx-overlay" />
          <AlertDialog.Content className="rdx-dialog">
            <div className="rdx-dialog-head">
              <AlertDialog.Title className="rdx-dialog-title">
                {confirmModal?.title}
              </AlertDialog.Title>
            </div>
            <AlertDialog.Description className="rdx-dialog-body">
              {confirmModal?.description}
            </AlertDialog.Description>
            <div className="rdx-dialog-foot">
              <AlertDialog.Cancel asChild>
                <button
                  type="button"
                  className="rdx-btn-secondary"
                  onClick={() => resolveConfirm(false)}
                >
                  {confirmModal?.cancelLabel ?? '取消'}
                </button>
              </AlertDialog.Cancel>
              <AlertDialog.Action asChild>
                <button
                  type="button"
                  className={confirmModal?.destructive ? 'rdx-btn-danger' : 'rdx-btn-primary'}
                  onClick={() => resolveConfirm(true)}
                >
                  {confirmModal?.confirmLabel ?? '确认'}
                </button>
              </AlertDialog.Action>
            </div>
          </AlertDialog.Content>
        </AlertDialog.Portal>
      </AlertDialog.Root>

      {/* 未保存修改三选一守卫弹窗 */}
      <AlertDialog.Root
        open={Boolean(unsavedGuardModal)}
        onOpenChange={(open) => {
          if (!open && unsavedGuardModal) resolveUnsavedGuard('cancel');
        }}
      >
        <AlertDialog.Portal>
          <AlertDialog.Overlay className="rdx-overlay" />
          <AlertDialog.Content className="rdx-dialog">
            <div className="rdx-dialog-head">
              <AlertDialog.Title className="rdx-dialog-title">
                当前方案有未保存的修改
              </AlertDialog.Title>
            </div>
            <AlertDialog.Description className="rdx-dialog-body">
              即将执行「{unsavedGuardModal?.actionLabel}」。请选择是否先保存画布上的未保存修改：
            </AlertDialog.Description>
            <div className="rdx-dialog-foot">
              <AlertDialog.Cancel asChild>
                <button
                  type="button"
                  className="rdx-btn-secondary"
                  onClick={() => resolveUnsavedGuard('cancel')}
                >
                  取消
                </button>
              </AlertDialog.Cancel>
              <button
                type="button"
                className="rdx-btn-secondary"
                onClick={() => resolveUnsavedGuard('discard')}
              >
                {unsavedGuardModal?.discardLabel ?? '放弃修改并继续'}
              </button>
              <AlertDialog.Action asChild>
                <button
                  type="button"
                  className="rdx-btn-primary"
                  onClick={() => resolveUnsavedGuard('save')}
                >
                  保存并继续
                </button>
              </AlertDialog.Action>
            </div>
          </AlertDialog.Content>
        </AlertDialog.Portal>
      </AlertDialog.Root>

      {/* 全局单行输入弹窗 */}
      <Dialog.Root
        open={Boolean(promptModal)}
        onOpenChange={(open) => {
          if (!open && promptModal) resolvePrompt(null);
        }}
      >
        <Dialog.Portal>
          <Dialog.Overlay className="rdx-overlay" />
          <Dialog.Content className="rdx-dialog">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                resolvePrompt(draft);
              }}
            >
              <div className="rdx-dialog-head">
                <Dialog.Title className="rdx-dialog-title">
                  {promptModal?.title}
                </Dialog.Title>
                <Dialog.Close asChild>
                  <button
                    type="button"
                    className="hdr-icon-btn"
                    onClick={() => resolvePrompt(null)}
                    aria-label="关闭"
                  >
                    <X size={16} />
                  </button>
                </Dialog.Close>
              </div>
              <div className="rdx-dialog-body">
                {promptModal?.description && <div>{promptModal.description}</div>}
                <input
                  type="text"
                  autoFocus
                  className="rdx-dialog-input"
                  value={draft}
                  placeholder={promptModal?.placeholder}
                  onChange={(e) => setDraft(e.target.value)}
                />
              </div>
              <div className="rdx-dialog-foot">
                <button
                  type="button"
                  className="rdx-btn-secondary"
                  onClick={() => resolvePrompt(null)}
                >
                  {promptModal?.cancelLabel ?? '取消'}
                </button>
                <button type="submit" className="rdx-btn-primary">
                  {promptModal?.confirmLabel ?? '确定'}
                </button>
              </div>
            </form>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>

      {/* 快捷键参考弹窗 */}
      <Dialog.Root open={shortcutsHelpOpen} onOpenChange={setShortcutsHelpOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="rdx-overlay" />
          <Dialog.Content className="rdx-dialog">
            <div className="rdx-dialog-head">
              <Dialog.Title className="rdx-dialog-title">快捷键参考</Dialog.Title>
              <Dialog.Close asChild>
                <button type="button" className="hdr-icon-btn" aria-label="关闭">
                  <X size={16} />
                </button>
              </Dialog.Close>
            </div>
            <div className="rdx-dialog-body">
              <div className="rdx-shortcuts-grid">
                {SHORTCUT_ITEMS.map(([keyLabel, desc]) => (
                  <div key={keyLabel} className="rdx-shortcut-row">
                    <span>{desc}</span>
                    <span className="rdx-kbd-group">
                      {keyLabel.split(' / ').map((part, idx) => (
                        <span key={part} className="rdx-kbd-part">
                          {idx > 0 && <span className="rdx-kbd-sep">/</span>}
                          <span className="rdx-kbd">{part}</span>
                        </span>
                      ))}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
