import { useEffect, useRef, useState } from 'react';
import { number, useText } from './i18n';
import { api, ApiError, messageOf, pct, type Answers, type Assessment, type QuestionnaireData } from './api';
import { GoalForm } from './Performance';

const sample: Answers = {
  withdrawal_currency: 'USD', goal: 'growth', horizon: 'long', withdrawal: 5000, funds: 50000, emergency: 'high', essentials: 'no',
  drawdown: 'high', scenario: 'buy', history: 'some', frequency: 'few', products: 'funds', limit: 'used',
};

export function Questionnaire({ replay, done }: { replay: boolean; done: (assessment: Assessment) => void }) {
  const t = useText();
  const [model, setModel] = useState<QuestionnaireData>();
  const [answers, setAnswers] = useState<Answers>({});
  const [step, setStep] = useState(0);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [failure, setFailure] = useState('');
  const [working, setWorking] = useState(false);
  const saves = useRef<Promise<unknown>>(Promise.resolve());

  function save(answers: Answers, step: number) {
    const request = saves.current.catch(() => undefined).then(() => api('/questionnaire/progress', {
      method: 'POST', keepalive: true, body: JSON.stringify({ answers, step }),
    }));
    saves.current = request;
    void request.catch((error) => setFailure(messageOf(error)));
    return request;
  }
  useEffect(() => {
    const controller = new AbortController();
    void api<QuestionnaireData>('/questionnaire', { signal: controller.signal }).then((result) => {
      if (!controller.signal.aborted) { setModel(result); setAnswers(result.answers); setStep(result.step); }
    }).catch((error) => { if (!controller.signal.aborted) setFailure(messageOf(error)); });
    return () => controller.abort();
  }, []);
  const question = model?.questions[step];
  if (!model || !question) return <p role="status">{t(failure || 'Loading questionnaire…')}</p>;
  const last = step === model.questions.length - 1;
  const answer = answers[question.id];
  function setAnswer(value: string | number) {
    const updated = { ...answers, [question!.id]: value };
    setAnswers(updated);
    void save(updated, step);
    setErrors((old) => ({ ...old, [question!.id]: '' }));
    setFailure('');
  }
  async function next() {
    setWorking(true);
    setFailure('');
    try {
      if (!last) {
        await save(answers, step + 1);
        setStep(step + 1);
        return;
      }
      await saves.current.catch(() => undefined);
      const result = await api<{ assessment: Assessment }>('/questionnaire', { method: 'POST', body: JSON.stringify(answers) });
      done(result.assessment);
    } catch (error) {
      if (error instanceof ApiError && error.fields) {
        setErrors(error.fields);
        const problem = Math.max(0, model!.questions.findIndex((item) => Boolean(error.fields?.[item.id])));
        setStep(problem);
        void save(answers, problem);
      }
      setFailure(messageOf(error));
    } finally {
      setWorking(false);
    }
  }
  return <section className="panel question-panel">
    <div className="panel-head"><div><p className="eyebrow">{t('Investor profile')}</p><h1>{t('Risk questionnaire')}</h1></div>
      {replay && <button className="secondary" disabled={working} onClick={() => {
        setAnswers(sample); setStep(0); setErrors({}); setFailure(''); void save(sample, 0);
      }}>{t('Load Replay example')}</button>}
    </div>
    {model.assessment && <p className="empty-row">{t(model.assessment.explanation)}</p>}
    <div className="progress-line"><span>{t('Question {step} of {total}', { step: number(step + 1), total: number(model.questions.length) })}</span>
      <progress max={model.questions.length} value={step + 1} aria-label="Questionnaire progress" /></div>
    <form onSubmit={(event) => { event.preventDefault(); void next(); }}>
      <fieldset key={question.id} disabled={working}>
        <legend>{t(question.prompt)}</legend>
        {question.options ? Object.entries(question.options).map(([value, label]) => <label className="answer" key={value}>
          <input type="radio" name={question.id} value={value} checked={answer === value} onChange={() => setAnswer(value)} required />
          <span>{t(label)}</span>
        </label>) : <div className="amount-input">
          {question.id === 'withdrawal' ? <select aria-label={t('Withdrawal currency')} value={answers.withdrawal_currency ?? 'USD'}
            onChange={(event) => {
              const updated = { ...answers, withdrawal_currency: event.target.value };
              setAnswers(updated); void save(updated, step);
            }}>
            <option>USD</option><option>HKD</option>
          </select> : <span>USD</span>}
          <input type="number" step=".01" min={question.id === 'funds' ? '.01' : '0'}
            aria-label={t(question.prompt)} max={1e9} value={answer ?? ''}
            onChange={(event) => setAnswer(event.target.value === '' ? '' : event.target.valueAsNumber)} required />
        </div>}
        {errors[question.id] && <p className="inline-error" role="alert">{t(errors[question.id])}</p>}
      </fieldset>
      {failure && !errors[question.id] && <p className="inline-error" role="alert">{t(failure)}</p>}
      <div className="question-actions">
        <button type="button" className="secondary" disabled={!step || working} onClick={() => { setStep(step - 1); void save(answers, step - 1); }}>{t('Back')}</button>
        <button type="submit" className="primary" disabled={working}>{t(working ? 'Estimating allocation…' : last ? 'Calculate allocation' : 'Continue')} <span aria-hidden="true">→</span></button>
      </div>
    </form>
  </section>;
}

export function AssessmentSummary({ assessment }: { assessment: Assessment }) {
  const t = useText();
  const [goal, setGoal] = useState(false);
  const [goalSaved, setGoalSaved] = useState(false);
  return <section className="panel question-panel">
    <div className="panel-head"><div><h1>{t('Risk assessment')}</h1><p>{t('Review the rules that govern your allocation.')}</p></div></div>
    <dl className="facts assessment-facts">
      <div><dt>{t('Risk category')}</dt><dd>{t(assessment.category)}</dd></div>
      <div><dt>{t('Financial capacity for loss')}</dt><dd>{t(assessment.capacity)}</dd></div>
      <div><dt>{t('Risk tolerance')}</dt><dd>{t(assessment.tolerance)}</dd></div>
      <div><dt>{t('Trading experience')}</dt><dd>{t(assessment.experience)}</dd></div>
      <div><dt>{t('Equity cap')}</dt><dd>{pct(assessment.constraints.equity_cap)}</dd></div>
      <div><dt>{t('Cash floor')}</dt><dd>{pct(assessment.constraints.cash_floor)}</dd></div>
      <div><dt>{t('Volatility budget')}</dt><dd>{pct(assessment.constraints.vol_budget)}</dd></div>
      <div><dt>{t('Individual-stock limit')}</dt><dd>{pct(assessment.stock_cap)} {t('per stock')}</dd></div>
    </dl>
    <p>{t(assessment.explanation)}</p>
    <ul>{assessment.capacity_notes.map((reason) => <li key={reason}>{t(reason.startsWith('Planned withdrawals reserve at least ') ? 'Planned withdrawals reserve at least {weight} in cash.' : reason, { weight: reason.match(/\d+(?:\.\d+)?%/)?.[0] ?? '' })}</li>)}</ul>
    {goal && <GoalForm saved={() => { setGoal(false); setGoalSaved(true); }} cancel={() => setGoal(false)} />}
    {goalSaved && <p role="status">{t('Portfolio goal saved.')}</p>}
    <div className="question-actions">
      {!goal && !goalSaved && <button className="secondary" onClick={() => setGoal(true)}>{t('Set an optional goal')}</button>}
      <a className="secondary" href="#report">{t('View allocation report')}</a>
      <a className="primary" href="#dashboard">{t('Continue to dashboard')}</a>
    </div>
  </section>;
}
