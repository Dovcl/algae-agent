import type { ReactNode } from 'react'
import { EXAMPLES } from '../../examples'
import { MAP_CREDIT, QUESTIONS, SITES, VARIABLES, type Page } from './data'
import { Bullets, DateFlow, OutLink, Row } from './parts'

const example = (key: string) => EXAMPLES.find((e) => e.key === key)!.example

/** 빈칸을 누르면 넣을 수 있는 값이 있는 페이지로 간다 (Figma Manual/Slot 설명). */
const SLOT_PAGE: Record<string, Page> = {
  지점: '지점',
  조회일: '날짜',
  기준일: '날짜',
  변수: '변수',
  '변경 변수': '변수',
}

function Template({ text, onPage }: { text: string; onPage: (p: Page) => void }) {
  return (
    <p className="manual-template">
      {text.split(/(\[[^\]]+\])/).map((part, i) => {
        if (!part.startsWith('[')) return part
        const page = SLOT_PAGE[part.slice(1, -1)]
        return page ? (
          <button key={i} type="button" title={`${page} 보기`} onClick={() => onPage(page)}>{part}</button>
        ) : (
          <strong key={i}>{part}</strong>
        )
      })}
    </p>
  )
}

export function QuestionsPage({ compact, onPage, onInsert, next }: {
  compact: boolean
  onPage: (p: Page) => void
  onInsert: (text: string) => void
  next: ReactNode
}) {
  const guide = <p className="manual-lead">대괄호 안을 원하는 지점, 날짜, 조건으로 바꿔 쓰세요. 날짜에는 연도를 넣습니다.</p>
  return (
    <>
      {compact ? (
        guide
      ) : (
        <>
          <p className="manual-lead">
            녹조 관측값을 찾고, 7일 후 유해남조류 세포수를 예측하거나 관측 상황에 따른 대응 조치를 확인할 때 사용합니다.
          </p>
          <div className="manual-questions-head">
            <h2>질문 {QUESTIONS.length}가지</h2>
            {guide}
          </div>
        </>
      )}
      <ul className="manual-questions">
        {QUESTIONS.map((q) => (
          <li key={q.key}>
            <div className="manual-question-type">
              <h3>{q.title}</h3>
              <p lang="en">{q.typeEn}</p>
              <p lang="en">{q.taskEn}</p>
            </div>
            <div className="manual-question-text">
              <Template text={q.template} onPage={onPage} />
              <p>{q.tip}</p>
            </div>
            <button type="button" className="manual-btn" aria-label={`${q.title} 예시 넣기`} onClick={() => onInsert(example(q.key))}>
              예시 넣기
            </button>
          </li>
        ))}
      </ul>
      {next}
    </>
  )
}

export function AnswersPage({ next }: { next: ReactNode }) {
  return (
    <>
      <div className="manual-intro">
        <h2>답변 읽는 법</h2>
        <p className="manual-lead">질문 예시 네 가지에 앱이 어떤 답을 주는지 보여줍니다.</p>
      </div>
      <div className="manual-rows">
        <Row title="특정 날짜의 관측값">
          <p className="manual-asked">{example('obs')}</p>
          <p className="manual-value">30,965 cells/mL</p>
          <p>
            칠서의 원자료에서 확인되는 값입니다. 이어서 “수온도 추가해줘”라고 하면 같은 날짜의 수온 23.6 °C를 함께 확인할 수
            있습니다.
          </p>
        </Row>
        <Row title="일주일 뒤의 세포수 예측">
          <p className="manual-asked">{example('fc')}</p>
          <p className="manual-value">약 193 cells/mL</p>
          <p>2023년 7월 10일 예측값의 중앙값입니다.</p>
          <p>이 예시에는 총인 입력이 학습 범위를 벗어났다는 표시가 있습니다.</p>
        </Row>
        <Row title="관측 상황에 맞는 대응">
          <p className="manual-asked">{example('mg')}</p>
          <p>1,500은 질문하는 사람이 정한 가정값입니다. 답변에서 다음을 확인하세요.</p>
          <Bullets items={['한 차례 관측으로 안내할 수 있는 조치', '추가 관측이 필요한 판단', '근거 문서의 쪽수']} />
          <p>실제 발령 여부는 관할 기관의 발표에서 확인합니다.</p>
        </Row>
        <Row title="입력 조건을 바꾼 예측">
          <p className="manual-asked">{example('sc')}</p>
          <DateFlow
            steps={[
              { date: '6월 6일', role: '총인 10% 감소', note: '첫째 입력' },
              { date: '6월 13일', role: '총인 10% 감소', note: '기준일' },
              { date: '6월 20일', role: '예측하는 날', note: '7일 후' },
            ]}
          />
          <p>기본 예측, 변경 예측, 두 중앙값의 차이를 함께 읽으세요. 이 차이는 가정한 조건에서 계산한 모델의 반응입니다.</p>
          <p>변화율(%)은 변경 전 중앙값을 기준으로 계산합니다. 기준값이 0이면 변화량(cells/mL)을 확인하세요.</p>
        </Row>
        <Row title="답변의 근거">
          <p>답변에 나온 수치와 문서는 “상세 근거”에서 확인합니다.</p>
          <p>
            “조회·계산 결과로 구성한 답변”은 언어모델의 문장 대신 조회하고 계산한 값으로 채운 답변입니다. “일부 항목 확인 못함”이나 “답변 생성 실패”가 보이면 확보한 자료를 상세 근거에서 확인하세요.
          </p>
        </Row>
        <Row title="단위">
          <p>cells/mL는 물 1 mL에 들어 있는 세포 수입니다.</p>
        </Row>
      </div>
      {next}
    </>
  )
}

function ScopeFigure() {
  const rows = [
    { name: '지점 자체', up: false, site: true },
    { name: '상류', up: true, site: false },
    { name: '상류와 지점', up: true, site: true },
  ]
  return (
    <div className="manual-scope">
      <p aria-hidden><span>상류</span><span>지점</span></p>
      <ul>
        {rows.map((r) => (
          <li key={r.name}>
            <span className="manual-scope-line" aria-hidden>
              <i className={r.up ? 'is-on' : ''} />
              <i className={r.site ? 'is-on' : ''} />
            </span>
            <strong>{r.name}</strong>
          </li>
        ))}
      </ul>
    </div>
  )
}

export function VariablesPage({ compact, next }: { compact: boolean; next: ReactNode }) {
  return (
    <>
      <div className="manual-vars">
        <div>
          <h2>변수 {VARIABLES.length}개</h2>
          <p className="manual-lead">
            질문에는 한국어 변수 이름을 그대로 쓰면 됩니다.<br />
            관측 조회는 고른 지점의 자료만 읽습니다.
            {compact && <><br />따로 적지 않은 변수는 38곳 모두 자료가 있습니다.</>}
          </p>
        </div>
        {compact ? (
          <ul className="manual-vars-list">
            {VARIABLES.map((v) => (
              <li key={v.name}>
                <strong>{v.name}</strong>
                <span>{v.unit}</span>
                {v.missing.length > 0 && (
                  <small>{SITES.length - v.missing.length}곳에 자료 있음. 없는 곳: {v.missing.join(', ')}</small>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <table className="manual-vars-table">
            <thead>
              <tr>{['변수', '자료가 있는 지점', '단위', '자료가 없는 지점'].map((h) => <th key={h} scope="col">{h}</th>)}</tr>
            </thead>
            <tbody>
              {VARIABLES.map((v) => (
                <tr key={v.name}>
                  <th scope="row">{v.name}</th>
                  <td>{SITES.length - v.missing.length}곳</td>
                  <td>{v.unit}</td>
                  <td className={v.missing.length ? 'is-missing' : ''}>{v.missing.join(', ') || '없음'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      <div className="manual-rows">
        <Row title="시나리오에서 바꿀 수 있는 변수">
          <p>
            위 9개 중 그 지점의 모델에 들어가는 변수를 최근 2주에 대해 바꿀 수 있습니다. 예보 최고기온(°C)은 예측하는 주의
            입력입니다. 관측 기온과 예보 최고기온은 이름과 기간을 구분해 적으세요.
          </p>
        </Row>
        <Row title="변경량 적기">
          <p>
            “총인을 10% 감소”처럼 변수 바로 뒤에 크기와 방향을 적습니다. 10% 감소는 각 입력값에 0.9를 곱한다는 뜻입니다. 여러
            변수를 바꿀 때는 변수마다 변경량을 붙이세요.
          </p>
          <p>감소율이 100%를 넘으면 계산이 멈춥니다.</p>
        </Row>
        <Row title="수위와 방류량의 범위">
          <ScopeFigure />
          <p>
            셋 중 어느 자료를 바꾸는지 적으세요. 채운 점이 바꾸는 곳입니다. 그 범위의 자료가 있어야 하며, 실제 적용된 항목과
            날짜는 답변에서 확인할 수 있습니다.
          </p>
        </Row>
        <Row title="예측할 수 있는 변수">
          <p>7일 후 예측은 유해남조류 세포수(cells/mL)만 됩니다. 수온, 총인 등은 관측값 조회나 모델 입력 조건으로 쓰세요.</p>
        </Row>
      </div>
      {next}
    </>
  )
}

export function GuidePage() {
  return (
    <>
      <div className="manual-intro">
        <h2>실행과 접속</h2>
      </div>
      <div className="manual-rows">
        <Row title="실행">
          <p>배포 ZIP을 모두 푼 뒤 컴퓨터에 맞는 파일을 엽니다. Linux에서는 배포 폴더에서 실행합니다.</p>
          <dl className="manual-run">
            <dt>Windows</dt>
            <dd>ALGENT.exe</dd>
            <dt>macOS</dt>
            <dd>ALGENT.app</dd>
            <dt>Linux</dt>
            <dd>bash start.sh</dd>
          </dl>
        </Row>
        <Row title="접속">
          <p>준비가 끝나면 브라우저가 열립니다. 직접 접속할 때는 아래 주소를 쓰세요.</p>
          <p className="manual-address">127.0.0.1:8100</p>
        </Row>
        <Row title="첫 질문">
          <p>첫 화면의 “질문 예시”를 눌러 입력창에 넣고, 고친 뒤 Enter나 “보내기”를 누릅니다.</p>
        </Row>
      </div>
      <div className="manual-intro is-second">
        <h2>사용한 자료</h2>
        <p className="manual-lead">ALGent 1.3.0, 답변 엔진 4.7.5 기준입니다.</p>
      </div>
      <div className="manual-rows">
        <Row title="관리 문서">
          <Bullets
            items={['조류경보제 운영 매뉴얼(2025)', '정수장 조류 대응 가이드라인(2017)', '2024년 조류(녹조) 발생과 대응 연차보고서']}
          />
          <OutLink href="https://www.water.or.kr/upload/board/2026/04/20260416110044_1.pdf#page=23">공식 문서 보기</OutLink>
          <p>답변에서 사용한 문서명, 쪽수, 적용 구간을 확인하세요.</p>
        </Row>
        <Row title="관측 자료와 예측 확인">
          <p>
            관측 CSV 38개와 변수 목록을 대조했습니다. 예측 가능한 18곳 모두 2023년 7월 3일 기준으로 실제 예측 계산을 확인했고,
            기준일 103개는 입력 요건을 검사했습니다.
          </p>
        </Row>
        <Row title="지점 위치">
          <p>
            좌표는 2025년 8월 운영 매뉴얼 표 2·3(본문 19~23쪽, 25쪽)의 채수 위치입니다. 모델이 없는 17곳은 통합 조류측정망의
            날짜별 관측값과 대조해 지명을 확인했습니다.
          </p>
        </Row>
        <Row title="지도">
          <p>{MAP_CREDIT}</p>
        </Row>
      </div>
    </>
  )
}
