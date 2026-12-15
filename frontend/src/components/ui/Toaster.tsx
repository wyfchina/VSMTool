import { useEffect } from 'react';
import * as ToastPrimitive from '@radix-ui/react-toast';
import { AlertTriangle, Check, Info, X } from 'lucide-react';
import { useUiStore, type ToastVariant } from '../../store/useUiStore';
import { useVsmStore } from '../../store/useVsmStore';

function VariantIcon({ variant }: { variant: ToastVariant }) {
  if (variant === 'success') return <Check size={12} strokeWidth={2.5} />;
  if (variant === 'warning') return <AlertTriangle size={12} strokeWidth={2.3} />;
  if (variant === 'error') return <X size={12} strokeWidth={2.5} />;
  return <Info size={12} strokeWidth={2.3} />;
}

export function Toaster() {
  const toasts = useUiStore((s) => s.toasts);
  const pushToast = useUiStore((s) => s.pushToast);
  const dismissToast = useUiStore((s) => s.dismissToast);

  const storeToast = useVsmStore((s) => s.toast);
  const storeError = useVsmStore((s) => s.error);
  const clearStoreToast = useVsmStore((s) => s.clearToast);

  useEffect(() => {
    if (storeError) {
      pushToast(storeError, 'error');
      clearStoreToast();
    } else if (storeToast) {
      pushToast(storeToast, 'success');
      clearStoreToast();
    }
  }, [storeToast, storeError, pushToast, clearStoreToast]);

  return (
    <ToastPrimitive.Provider swipeDirection="right" duration={4000}>
      {toasts.map((item) => (
        <ToastPrimitive.Root
          key={item.id}
          className="rdx-toast"
          open
          onOpenChange={(open) => {
            if (!open) dismissToast(item.id);
          }}
        >
          <span className={`rdx-toast-icon is-${item.variant}`}>
            <VariantIcon variant={item.variant} />
          </span>
          <ToastPrimitive.Description className="rdx-toast-msg">
            {item.message}
          </ToastPrimitive.Description>
          <ToastPrimitive.Close asChild>
            <button type="button" className="rdx-toast-close" aria-label="关闭提示">
              <X size={14} />
            </button>
          </ToastPrimitive.Close>
        </ToastPrimitive.Root>
      ))}
      <ToastPrimitive.Viewport className="rdx-toast-viewport" />
    </ToastPrimitive.Provider>
  );
}
