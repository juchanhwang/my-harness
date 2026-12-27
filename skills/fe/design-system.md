# Design System

> TDS(Toss Design System) 패턴을 참고한 컴포넌트 설계 원칙. shadcn/ui 기반으로 커스텀 디자인 시스템을 구축한다.

## 목차

- [1. TDS (Toss Design System) 패턴](#1-tds-toss-design-system-패턴) — 핵심 원칙, 컴포넌트 계층
- [2. 컴포넌트 설계 원칙](#2-컴포넌트-설계-원칙) — Headless + Styled, Compound Component, cva
- [3. shadcn/ui 활용 패턴](#3-shadcnui-활용-패턴) — 원칙, 커스텀
- [4. 토큰 기반 스타일링](#4-토큰-기반-스타일링) — Design Tokens, `cn`
- [5. 컴포넌트 문서화](#5-컴포넌트-문서화)

***

## 1. TDS (Toss Design System) 패턴

토스의 디자인 시스템은 **일관성, 재사용성, 접근성**을 핵심으로 한다.

### 핵심 원칙

1. **Composable**: "컴포넌트는 조합 가능해야 한다. 하나의 만능 컴포넌트보다 작은 조각을 조합하는 방식"
2. **Consistent**: 같은 컴포넌트는 어디서든 같은 모습과 동작을 한다.
3. **Accessible**: 모든 컴포넌트에 접근성이 내장되어 있다.

### 컴포넌트 계층

```
Foundation (Token)
  └── Primitive (기본 UI 요소: Button, Input, Select...)
      └── Pattern (복합 패턴: SearchInput, DateRangePicker...)
          └── Feature (비즈니스 로직 포함: OrderForm, PaymentWidget...)
```

***

## 2. 컴포넌트 설계 원칙

### Headless + Styled 분리

로직과 스타일을 분리하면 재사용성이 높아진다.

```tsx
// hooks/useToggle.ts — Headless 로직
function useToggle(initialValue = false) {
  const [isOn, setIsOn] = useState(initialValue);
  const toggle = useCallback(() => setIsOn(prev => !prev), []);
  const on = useCallback(() => setIsOn(true), []);
  const off = useCallback(() => setIsOn(false), []);
  return { isOn, toggle, on, off };
}

// components/ui/Switch.tsx — Styled 컴포넌트
function Switch({ checked, onChange, label }: SwitchProps) {
  return (
    <label className="flex items-center gap-2">
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        onClick={() => onChange(!checked)}
        className={cn(
          'relative h-6 w-11 rounded-full transition-colors',
          checked ? 'bg-primary' : 'bg-input'
        )}
      >
        <span className={cn(
          'absolute top-0.5 left-0.5 h-5 w-5 rounded-full bg-background transition-transform dark:bg-foreground',
          checked && 'translate-x-5 dark:bg-primary-foreground'
        )} />
      </button>
      <span>{label}</span>
    </label>
  );
}
```

### Compound Component 패턴

"복잡한 컴포넌트는 하위 컴포넌트를 조합하여 구성"한다.

```tsx
// Compound Component
export function Card({ children, className }: PropsWithChildren<{ className?: string }>) {
  return (
    <div className={cn('rounded-lg border border-border bg-card p-6 text-card-foreground', className)}>
      {children}
    </div>
  );
}

export function CardHeader({ children }: PropsWithChildren) {
  return <div className="mb-4 border-b border-border pb-4">{children}</div>;
}

export function CardTitle({ children }: PropsWithChildren) {
  return <h3 className="text-lg font-semibold">{children}</h3>;
}

export function CardContent({ children }: PropsWithChildren) {
  return <div>{children}</div>;
}

// 사용
<Card>
  <CardHeader>
    <CardTitle>주문 상세</CardTitle>
  </CardHeader>
  <CardContent>
    <OrderDetails order={order} />
  </CardContent>
</Card>
```

### Variant 패턴 (cva)

`class-variance-authority`로 컴포넌트 변형을 관리한다.

```tsx
import { cva, type VariantProps } from 'class-variance-authority';

const buttonVariants = cva(
  'inline-flex items-center justify-center rounded-md font-medium transition-colors focus-visible:outline-hidden focus-visible:ring-2 disabled:pointer-events-none disabled:opacity-50',
  {
    variants: {
      variant: {
        primary: 'bg-primary text-primary-foreground hover:bg-primary/90',
        secondary: 'bg-secondary text-secondary-foreground hover:bg-secondary/80',
        ghost: 'hover:bg-accent hover:text-accent-foreground',
        destructive: 'bg-destructive text-white hover:bg-destructive/90 dark:bg-destructive/60',
      },
      size: {
        sm: 'h-8 px-3 text-sm',
        md: 'h-10 px-4 text-sm',
        lg: 'h-12 px-6 text-base',
      },
    },
    defaultVariants: {
      variant: 'primary',
      size: 'md',
    },
  }
);

type ButtonProps = ComponentPropsWithoutRef<'button'> & VariantProps<typeof buttonVariants>;

function Button({ variant, size, className, ...props }: ButtonProps) {
  return <button className={cn(buttonVariants({ variant, size }), className)} {...props} />;
}
```

***

## 3. shadcn/ui 활용 패턴

### 원칙

shadcn/ui는 **복사해서 사용하는** 컴포넌트 라이브러리다. 코드를 소유하므로 자유롭게 커스텀할 수 있다.

```bash
# 컴포넌트 추가
npx shadcn@latest add button dialog select
```

### 커스텀 가이드

```
components/
└── ui/                    # shadcn/ui 기본 컴포넌트 (수정 최소화)
    ├── button.tsx
    ├── dialog.tsx
    └── input.tsx
└── custom/                # 프로젝트 전용 확장 컴포넌트
    ├── search-input.tsx   # ui/input 기반 확장
    └── confirm-dialog.tsx # ui/dialog 기반 확장
```

* `ui/` 디렉토리: "shadcn/ui 원본에 가깝게 유지. 업데이트 추적 용이"
* `custom/` 디렉토리: 프로젝트 전용 확장. ui/ 컴포넌트를 조합하여 구성.

***

## 4. 토큰 기반 스타일링

### Design Tokens

"디자인 시스템의 기본 값(색상, 간격, 폰트 등)을 CSS 변수로 정의"한다. Tailwind v4는 `@theme`에 적은 변수로 유틸리티 클래스를 만든다. `tailwind.config.ts`는 쓰지 않는다. 테마로 바뀌는 값을 `:root`/`.dark`에 두고 `@theme inline`으로 연결하는 이유는 [styling.md §2](styling.md#2-디자인-토큰--theme-inline-패턴) 참조.

```css
/* globals.css */
@import "tailwindcss";

/* dark: 클래스가 OS 설정이 아니라 .dark를 따르게 한다 */
@custom-variant dark (&:where(.dark, .dark *));

/* 테마에 따라 바뀌는 값 */
:root {
  --background: oklch(1 0 0);
  --foreground: oklch(0.145 0 0);
  --card: oklch(1 0 0);
  --card-foreground: oklch(0.145 0 0);
  --primary: oklch(0.55 0.22 263);
  --primary-foreground: oklch(0.985 0 0);
  --secondary: oklch(0.97 0 0);
  --secondary-foreground: oklch(0.205 0 0);
  --muted: oklch(0.97 0 0);
  --muted-foreground: oklch(0.556 0 0);
  --accent: oklch(0.97 0 0);
  --accent-foreground: oklch(0.205 0 0);
  --destructive: oklch(0.577 0.245 27.325);
  --border: oklch(0.922 0 0);
  --input: oklch(0.922 0 0);
  --radius: 0.625rem;
}
.dark {
  --background: oklch(0.145 0 0);
  --foreground: oklch(0.985 0 0);
  --card: oklch(0.205 0 0);
  --card-foreground: oklch(0.985 0 0);
  --primary: oklch(0.65 0.19 260);
  --primary-foreground: oklch(0.205 0 0);
  --secondary: oklch(0.269 0 0);
  --secondary-foreground: oklch(0.985 0 0);
  --muted: oklch(0.269 0 0);
  --muted-foreground: oklch(0.708 0 0);
  --accent: oklch(0.269 0 0);
  --accent-foreground: oklch(0.985 0 0);
  --destructive: oklch(0.704 0.191 22.216);
  --border: oklch(1 0 0 / 10%);
  --input: oklch(1 0 0 / 15%);
}

/* 여기에 연결하지 않으면 bg-card 같은 클래스가 생기지 않는다 */
@theme inline {
  --color-background: var(--background);
  --color-foreground: var(--foreground);
  --color-card: var(--card);
  --color-card-foreground: var(--card-foreground);
  --color-primary: var(--primary);                        /* bg-primary, text-primary */
  --color-primary-foreground: var(--primary-foreground);
  --color-secondary: var(--secondary);
  --color-secondary-foreground: var(--secondary-foreground);
  --color-muted: var(--muted);
  --color-muted-foreground: var(--muted-foreground);
  --color-accent: var(--accent);
  --color-accent-foreground: var(--accent-foreground);
  --color-destructive: var(--destructive);
  --color-border: var(--border);
  --color-input: var(--input);
  --radius-lg: var(--radius);                             /* rounded-lg */
}

/* 바뀌지 않는 값 */
@theme {
  --font-sans: 'Pretendard', -apple-system, sans-serif;   /* font-sans */
  --text-title: 1.5rem;                                   /* text-title */
  --text-title--line-height: 1.3;
  --spacing-gutter: 1.25rem;                              /* p-gutter, gap-gutter */
}
```

- **간격 토큰에 `xs`·`sm`·`md`·`lg`·`xl` 이름을 쓰지 않는다.** `--spacing-md`를 만들면 `max-w-md`가 28rem이 아니라 그 간격 값이 된다. 용도로 이름을 짓는다(`gutter`, `section`).
- 글자 크기·radius·shadow·spacing 토큰을 추가하면 `cn()`에도 등록한다([styling.md §4](styling.md#4-cn--클래스-병합)).

### cn 유틸리티

```tsx
// lib/utils.ts
import { type ClassValue, clsx } from 'clsx';
import { twMerge } from 'tailwind-merge';

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}
```

***

## 5. 컴포넌트 문서화

Storybook으로 컴포넌트를 문서화하고, 인터랙티브하게 테스트한다.

```tsx
// Button.stories.tsx
import type { Meta, StoryObj } from '@storybook/nextjs-vite'; // 설치한 프레임워크 패키지. Vite 앱은 '@storybook/react-vite'
import { Button } from './button';

const meta: Meta<typeof Button> = {
  title: 'UI/Button',
  component: Button,
  argTypes: {
    variant: { control: 'select', options: ['primary', 'secondary', 'ghost', 'destructive'] },
    size: { control: 'select', options: ['sm', 'md', 'lg'] },
  },
};

export default meta;
type Story = StoryObj<typeof Button>;

export const Primary: Story = { args: { children: '버튼', variant: 'primary' } };
export const Secondary: Story = { args: { children: '버튼', variant: 'secondary' } };
```

***

> 📎 관련: [accessibility.md](accessibility.md) · [code-quality.md](code-quality.md)
