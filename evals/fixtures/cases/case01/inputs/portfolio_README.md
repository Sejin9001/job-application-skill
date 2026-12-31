# study-room-booking

한울대학교 컴퓨터공학과 졸업 프로젝트(2025-03 ~ 2025-11). 스터디룸 예약 서비스 백엔드 저장소입니다.
작성자: 김도현 (GitHub: example-dohyeon) / 연락처: dohyeon@example.com

## 소개
학과 학생이 스터디룸을 시간 단위로 예약하는 웹 서비스입니다. 4인 팀(백엔드 2, 프론트 2)으로 진행했고, 이 저장소는 백엔드입니다.

## 기술 스택
- Java 17, Spring Boot 3.2, Spring Data JPA
- MySQL 8, Redis (Redisson)
- Docker (docker-compose 개발 환경), GitHub Actions (빌드·테스트)
- Swagger(OpenAPI), JUnit 5

## 내가 맡은 부분
- 예약 생성·취소·조회 API
- 중복 예약 방지(Redis 분산 락)
- 예약 알림 메일 발송(모의 SMTP)
- 결제 모의 API
- 예약 목록 조회 쿼리 인덱스 개선

## 주요 내용
- 같은 시간대 중복 예약 문제를 Redis 분산 락으로 해결했고, 동시 요청 100건 테스트에서 1건만 성공하는 것을 확인했습니다.
- 예약 목록 조회를 인덱스로 개선해 응답 시간을 800ms에서 120ms로 줄였습니다.
- 서비스 계층 단위 테스트를 작성했습니다.

## 실행 방법
```
docker-compose up -d
./gradlew bootRun
```
API 문서: http://localhost:8080/swagger-ui.html

## 기간
2025-03 ~ 2025-11

## 다른 저장소
- log-mini-server: Spring Boot 로그 수집 학습용 프로젝트 (2026-01 ~ 2026-03). 로그 100만 줄 적재를 배치로 개선.
- algorithm-study: 백준 풀이 모음
