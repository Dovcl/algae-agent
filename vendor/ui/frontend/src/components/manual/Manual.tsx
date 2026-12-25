import { useLayoutEffect, useRef, useState } from 'react'
import { PAGES, questionName, SITES, type ManualSite, type MapArea, type Page, type SiteFilter } from './data'
import { DatesPage } from './DatesPage'
import { monthOf } from './dates'
import { AnswersPage, GuidePage, QuestionsPage, VariablesPage } from './pages'
import { SitesPage, type SitesView } from './SitesPage'
import './manual.css'

/** 이보다 좁으면 인앱 배치(한 단)를 쓴다. */
const WIDE = 900

interface Props {
  /** 예시 문장을 입력창에 넣는다. 보내지는 않는다. */
  onExample: (text: string) => void
  /** 지점 이름(또는 코드)을 입력창에 넣는다. */
  onSite: (name: string) => void
}

/** 사용 매뉴얼 6페이지. 웹 본문, 인앱 패널, 모바일 전체 화면이 같이 쓴다. 배치는 놓인 자리의 폭을 따른다. */
export default function Manual({ onExample, onSite }: Props) {
  const rootRef = useRef<HTMLDivElement>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  const [compact, setCompact] = useState<boolean | null>(null)
  const [page, setPage] = useState<Page>('질문')
  // 페이지를 오가도 고른 값이 남도록 여기에 둔다.
  const [site, setSite] = useState<ManualSite>(() => SITES.find((s) => s.name === '칠서')!)
  const [view, setView] = useState<SitesView>('map')
  const [filter, setFilter] = useState<SiteFilter>('all')
  const [area, setArea] = useState<MapArea>('전국')
  const [date, setDate] = useState('2023-06-12')
  const [month, setMonth] = useState('2023-06')

  useLayoutEffect(() => {
    const el = rootRef.current
    if (!el) return
    const measure = () => el.clientWidth > 0 && setCompact(el.clientWidth < WIDE)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  useLayoutEffect(() => {
    bodyRef.current?.scrollTo({ top: 0 })
  }, [page, view])

  function pickSite(s: ManualSite) {
    setSite(s)
    // 새 지점의 관측 시작보다 이른 날짜·달은 고를 수 없으므로 시작일로 옮긴다.
    if (date < s.firstDate) setDate(s.firstDate)
    if (month < monthOf(s.firstDate)) setMonth(monthOf(s.firstDate))
  }

  const nextPage = PAGES[PAGES.indexOf(page) + 1]
  const next = nextPage && (
    <button type="button" className="manual-btn manual-next" onClick={() => setPage(nextPage)}>
      다음: {nextPage}
    </button>
  )

  return (
    <div className={`manual ${compact ? 'is-compact' : 'is-wide'}`} ref={rootRef}>
      <nav className="manual-tabs" aria-label="매뉴얼 페이지">
        {PAGES.map((p) => (
          <button key={p} type="button" className={p === page ? 'is-active' : ''} aria-current={p === page ? 'page' : undefined} onClick={() => setPage(p)}>
            {p}
          </button>
        ))}
      </nav>
      <div className="manual-scroll" ref={bodyRef}>
        {compact !== null && (
          <div className={`manual-body ${page === '지점' && view === 'map' ? 'is-map' : ''}`}>
            {page === '질문' && <QuestionsPage compact={compact} onPage={setPage} onInsert={onExample} next={next} />}
            {page === '답변' && <AnswersPage next={next} />}
            {page === '지점' && (
              <SitesPage
                compact={compact}
                view={view}
                onView={setView}
                site={site}
                onSite={pickSite}
                filter={filter}
                onFilter={setFilter}
                area={area}
                onArea={setArea}
                onInsert={(s) => onSite(questionName(s))}
                next={next}
              />
            )}
            {page === '날짜' && (
              <DatesPage site={site} date={date} onDate={setDate} month={month} onMonth={setMonth} next={next} />
            )}
            {page === '변수' && <VariablesPage compact={compact} next={next} />}
            {page === '안내' && <GuidePage />}
          </div>
        )}
      </div>
    </div>
  )
}
