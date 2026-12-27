# Forms

> 핵심 메시지: **"React Hook Form + Zod. 이 조합이면 어떤 폼이든 커버 가능하다."**

## 목차

- [1. 기본 구조](#1-기본-구조)
- [2. 유효성 검증 전략](#2-유효성-검증-전략)
- [3. 복잡한 폼 패턴](#3-복잡한-폼-패턴) — 다단계 폼, `useFieldArray`
- [4. shadcn/ui 통합 — `Controller` + `Field`](#4-shadcnui-통합--controller--field)
- [5. 서버 액션 연동](#5-서버-액션-연동) — `ActionResult<T>`, `useActionState`, 권한 검증
- [❌ 안티패턴](#-안티패턴)

***

## 1. 기본 구조

```tsx
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';

const schema = z.object({
  email: z.email('올바른 이메일을 입력하세요'),
  password: z.string().min(8, '비밀번호는 8자 이상이어야 합니다'),
  name: z.string().min(2, '이름은 2자 이상이어야 합니다'),
});

type FormData = z.infer<typeof schema>;

function SignupForm() {
  const { register, handleSubmit, formState: { errors, isSubmitting } } = useForm<FormData>({
    resolver: zodResolver(schema),
  });

  const onSubmit = async (data: FormData) => {
    await signupAPI(data);
  };

  return (
    <form onSubmit={handleSubmit(onSubmit)}>
      <Input {...register('email')} error={errors.email?.message} />
      <Input {...register('password')} type="password" error={errors.password?.message} />
      <Input {...register('name')} error={errors.name?.message} />
      <Button type="submit" disabled={isSubmitting}>
        {isSubmitting ? '처리 중...' : '가입'}
      </Button>
    </form>
  );
}
```

***

## 2. 유효성 검증 전략

| 시점        | 방법                 | 용도                |
| --------- | ------------------ | ----------------- |
| 입력 중      | `mode: 'onChange'` | 비밀번호 강도, 실시간 피드백  |
| 포커스 벗어날 때 | `mode: 'onBlur'`   | 이메일, 전화번호 (기본 추천) |
| 제출 시      | `mode: 'onSubmit'` | 대부분의 폼            |

```tsx
const form = useForm<FormData>({
  resolver: zodResolver(schema),
  mode: 'onBlur',          // 포커스 벗어날 때 검증
  reValidateMode: 'onChange', // 에러 후에는 실시간 검증
});
```

> **검증 로직을 어디에 둘지**(필드마다 `register(..., { validate })` vs 스키마 한 곳 `zodResolver`)는 변경 단위가 필드인지 폼인지로 결정한다. 선택 기준표는 [code-quality.md §3.3 폼 응집도](code-quality.md#33-폼-응집도) 참조.

***

## 3. 복잡한 폼 패턴

### 다단계 폼 (Wizard)

[다음]에서 현재 단계의 필드만 검증하고, 통과해야 넘어간다. 검증 없이 넘기면 마지막 단계에서 제출할 때 화면에 없는 앞 단계의 에러 때문에 아무 반응이 없다.

```tsx
// 1단계, 2단계의 필드. fullSchema의 필드는 모두 어느 한 단계에 넣는다
const STEP_FIELDS: (keyof FullFormData)[][] = [['name', 'phone'], ['address']];

function MultiStepForm() {
  const [step, setStep] = useState(1);
  const form = useForm<FullFormData>({
    resolver: zodResolver(fullSchema),
  });

  const goNext = async () => {
    const isStepValid = await form.trigger(STEP_FIELDS[step - 1], { shouldFocus: true });
    if (isStepValid) setStep(step + 1);
  };

  // 제출할 때 앞 단계의 필드가 실패하면 그 단계로 돌아가 에러를 보여준다
  const onInvalid = (errors: FieldErrors<FullFormData>) => {
    const index = STEP_FIELDS.findIndex((fields) => fields.some((name) => errors[name]));
    if (index !== -1) setStep(index + 1);
  };

  return (
    <form
      onSubmit={
        step === 3
          ? form.handleSubmit(onSubmit, onInvalid)
          : (event) => {
              event.preventDefault(); // 앞 단계에서 Enter를 누르면 제출하지 않고 [다음]처럼 동작한다
              goNext();
            }
      }
    >
      {step === 1 && <PersonalInfoStep form={form} />}
      {step === 2 && <AddressStep form={form} />}
      {step === 3 && <ConfirmStep form={form} />}

      <div>
        {/* [다음]은 submit이어야 입력이 여러 개인 단계에서도 Enter가 동작한다. [이전]은 type="button"이 없으면 누를 때 폼이 제출된다 */}
        {step > 1 && <Button type="button" onClick={() => setStep(s => s - 1)}>이전</Button>}
        {step < 3 && <Button type="submit">다음</Button>}
        {step === 3 && <Button type="submit">제출</Button>}
      </div>
    </form>
  );
}
```

> 📎 출처: [React Hook Form · Multi-step forms](https://react-hook-form.com/advanced-usage/multi-step-forms)

### 동적 필드 (useFieldArray)

```tsx
const { fields, append, remove } = useFieldArray({
  control: form.control,
  name: 'items',
});

return fields.map((field, index) => (
  <div key={field.id}>
    <Input {...form.register(`items.${index}.name`)} />
    <Button type="button" onClick={() => remove(index)}>삭제</Button>
  </div>
));
```

> 📎 출처: [MDN · button `type`](https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/button#type) · [React Hook Form · useFieldArray](https://react-hook-form.com/docs/usefieldarray)

***

## 4. shadcn/ui 통합 — `Controller` + `Field`

shadcn 공식 가이드는 `Form`/`FormField` 래퍼 대신 React Hook Form의 `Controller`와 `Field`를 쓴다. 래퍼가 해 주던 `id`·`aria-invalid` 연결을 **직접 적어야 한다**. 프로젝트에 `components/ui/form.tsx`가 이미 있으면 그 방식을 유지한다.

```tsx
import { Controller } from 'react-hook-form';
import { Field, FieldError, FieldLabel } from '@/components/ui/field';

<form onSubmit={form.handleSubmit(onSubmit)}>
  <Controller
    control={form.control}
    name="email"
    render={({ field, fieldState }) => (
      <Field data-invalid={fieldState.invalid}>
        <FieldLabel htmlFor={field.name}>이메일</FieldLabel>
        <Input
          {...field}
          id={field.name}
          aria-invalid={fieldState.invalid}
          placeholder="email@example.com"
        />
        {fieldState.invalid && <FieldError errors={[fieldState.error]} />}
      </Field>
    )}
  />
</form>
```

> 📎 출처: [shadcn/ui · React Hook Form](https://ui.shadcn.com/docs/forms/react-hook-form)

***

## 5. 서버 액션 연동

> Next.js Server Actions 기본 동작/디렉티브/revalidate 규칙은 [`directives.md`](vendor/vercel/nextjs/references/directives.md)·[`data-patterns.md`](vendor/vercel/nextjs/references/data-patterns.md)를 필요할 때 Read한다. 이 절은 **이 스킬의 패턴**(`ActionResult<T>` 판별 유니온·권한 검증·클라이언트 바인딩)에 집중한다.

### 5.1 `ActionResult<T>` — 판별 유니온으로 반환

Server Action은 **예외를 throw하지 않고** 판별 유니온을 반환한다. 클라이언트가 타입 좁히기로 성공/실패 분기할 수 있다.

```tsx
// actions/create-user.ts
'use server';

import { z } from 'zod';
import { revalidatePath } from 'next/cache';

const schema = z.object({
  email: z.email(),
  name: z.string().min(2),
});

type ActionResult<T> =
  | { success: true; data: T }
  | {
      success: false;
      errors: Record<string, string[]>;
      values?: Record<string, string>; // 실패 시 입력값 복원용 (§5.2)
    };

export async function createUser(
  _prev: ActionResult<{ id: string }> | null,
  formData: FormData,
): Promise<ActionResult<{ id: string }>> {
  const raw = {
    email: String(formData.get('email') ?? ''),
    name: String(formData.get('name') ?? ''),
  };
  const parsed = schema.safeParse(raw);

  if (!parsed.success) {
    return {
      success: false,
      errors: z.flattenError(parsed.error).fieldErrors,
      values: raw,
    };
  }

  const user = await db.users.create(parsed.data);
  revalidatePath('/users');
  // 반환값은 브라우저로 전송된다. 레코드 전체가 아니라 화면에 필요한 값만 돌려준다
  return { success: true, data: { id: user.id } };
}
```

> 📎 출처: [Next.js 데이터 보안 가이드 · Controlling return values](https://nextjs.org/docs/app/guides/data-security#controlling-return-values)

### 5.2 클라이언트 바인딩 — `useActionState`

`useActionState`로 폼 상태·pending 플래그를 함께 관리한다. RHF와 병행할 때는 `mode: 'onSubmit'`으로 두고 서버 에러를 `state.errors`에서 수동 매핑한다.

> ⚠️ **React 19는 `<form action>`이 끝나면 비제어 입력을 초기화한다.** "Returning a validation error instead of throwing also triggers this reset." — [React 문서 · form](https://react.dev/reference/react-dom/components/form)
> 검증 실패를 throw하지 않고 `ActionResult`로 return하면 React에는 "성공"이라, 사용자가 입력한 값이 사라진다. 실패 결과에 `values`를 담아 `defaultValue`로 되돌린다. (React 19.3 + jsdom에서 확인: `defaultValue` 없으면 빈 값, 있으면 입력값 유지)
>
> `<select>`는 `defaultValue`만으로 안 된다. React는 마운트 뒤 바뀐 `defaultValue`를 select에 다시 적용하지 않아(`multiple`이 바뀔 때만 — [ReactDOMSelect.js `updateSelect`](https://github.com/facebook/react/blob/v19.2.0/packages/react-dom-bindings/src/client/ReactDOMSelect.js#L214-L230)), 초기화되면 처음 값으로 돌아간다. 복원할 값을 `key`로 걸어 다시 마운트한다: `<select name="grade" key={failed?.values?.grade} defaultValue={failed?.values?.grade ?? current}>`. (React 19.3 + jsdom에서 확인: `key` 없으면 처음 값, 있으면 고른 값 유지. input·textarea는 `defaultValue`만으로 유지)

```tsx
'use client';

import { useActionState } from 'react';
import { createUser } from '@/actions/create-user';

export function SignupForm() {
  const [state, formAction, isPending] = useActionState(createUser, null);

  return (
    <form action={formAction}>
      <Input
        name="email"
        defaultValue={state?.success === false ? state.values?.email : undefined}
        error={state?.success === false ? state.errors.email?.[0] : undefined}
      />
      <Input
        name="name"
        defaultValue={state?.success === false ? state.values?.name : undefined}
        error={state?.success === false ? state.errors.name?.[0] : undefined}
      />
      <Button type="submit" disabled={isPending}>
        {isPending ? '처리 중...' : '가입'}
      </Button>
    </form>
  );
}
```

### 5.3 권한 검증 — Server Action 진입 시점에 반드시

Server Action은 **공개 엔드포인트**다. 클라이언트에서 버튼을 숨기는 것과 권한 검증은 별개다. 액션 함수 첫 줄에서 세션과 role을 확인한다.

```tsx
'use server';

import { auth } from '@/lib/auth';

export async function deleteUser(id: string): Promise<ActionResult<void>> {
  const session = await auth();

  if (!session?.user) {
    return { success: false, errors: { _form: ['로그인이 필요합니다'] } };
  }

  if (session.user.role !== 'admin') {
    return { success: false, errors: { _form: ['권한이 없습니다'] } };
  }

  await db.users.delete({ where: { id } });
  revalidatePath('/users');
  return { success: true, data: undefined };
}
```

***

## ❌ 안티패턴

* **useState로 폼 관리**: 필드 10개면 useState 10개 → React Hook Form 사용
* **클라이언트만 검증**: 서버에서도 반드시 Zod 검증 (동일 스키마 공유)
* **에러 메시지 숨기기**: 에러는 즉시 필드 아래에 표시
* **에러를 화면에 그리지 않고 `handleSubmit(onSubmit)`만 등록**: Zod 검증 실패 시 `onSubmit`이 호출되지 않아 "제출 눌러도 무반응"으로 보인다. `transform` 전 단계에서 타입이 불일치하면 `ctx.addIssue` 커스텀 에러도 생성되지 않는다 → `formState.errors`를 화면에 그린다. 화면에 없는 필드(다단계 폼의 앞 단계 등)가 실패할 수 있으면 `handleSubmit(onSubmit, onError)`로 안내한다
* **제출 중 버튼 미비활성화**: 더블 제출 방지 필수 (`isSubmitting`)
* **Zod 스키마와 타입 따로 관리**: `z.infer<typeof schema>` 사용
* **Server Action에서 `throw new Error()`**: 판별 유니온으로 `return { success: false, ... }` — 예외는 네트워크/DB 장애 같은 예기치 못한 상황에만
* **`revalidatePath` 누락**: 성공 응답 후 캐시 무효화 안 하면 UI가 구 데이터를 보여준다
* **클라이언트 role 체크만**: 버튼 숨기기는 UX일 뿐, 권한 검증은 반드시 Server Action 진입 시점에서
* **민감 정보 로그**: Server Action 에러 로그에 비밀번호/토큰 포함 금지

***

> 📎 관련: [error-handling.md](error-handling.md) · [state-management.md](state-management.md) §Server Actions 패턴 · [`directives.md`](vendor/vercel/nextjs/references/directives.md)·[`data-patterns.md`](vendor/vercel/nextjs/references/data-patterns.md) (Next.js Server Actions 기본 동작)
